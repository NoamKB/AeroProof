import json

from langchain_core.exceptions import OutputParserException
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from pydantic import ValidationError

from worker.agent.schemas import Decomposition, FinalAssessment
from worker.agent.state import State
from worker.agent.tools import tools
from worker.errors import JobFailed


def decompose(state: State, model: BaseChatModel, prompts: dict[str, str]):
    """Decompose a regulatory requirement into independent,
    checkable obligations using structured LLM output.
    """
    requirement = state["requirement"]
    requirement_text = (
        f"Reference: {requirement['ref']}\n"
        f"Topic: {requirement['topic']}\n"
        f"Requirement: {requirement['text']}"
    )
    messages = [
        SystemMessage(content=prompts["decompose"]),
        HumanMessage(content=requirement_text),
    ]
    structured_model = model.with_structured_output(
        Decomposition,
        method="json_schema",
    )
    result = invoke_with_repair(
        structured_model,
        messages,
        node_name="Decomposition",
    )

    return {"obligations": result.obligations}


# Anthropic automatic prompt caching: the API puts a breakpoint on the request's last block and
# moves it forward as the investigation grows, so each agent turn reads what the previous turn
# sent (system prompt, tools, history, earlier tool results) from the cache instead of paying for
# it again. The default 5-minute lifetime is enough: turns follow each other within seconds.
# Only the agent turns: decompose and finalize are single requests, never resent.
CACHE_CONTROL = {"type": "ephemeral"}


def agent(state: State, model: BaseChatModel, prompts: dict[str, str]):
    """Execute one investigation turn using the available tools.
    Initialize the conversation on the first turn and preserve
    the investigation history across subsequent turns.
    """
    model_with_tools = model.bind_tools(tools, cache_control=CACHE_CONTROL)

    if not state["messages"]:
        # If there are no messages, we need to start the conversation with the model
        requirement = state["requirement"]
        obligations = "\n".join(f"{i}. {o}" for i, o in enumerate(state["obligations"], 1))
        messages = [
            SystemMessage(content=prompts["investigate"]),
            HumanMessage(
                content=prompts["opening"].format(
                    ref=requirement["ref"],
                    topic=requirement["topic"],
                    text=requirement["text"],
                    obligations=obligations,
                )
            ),
        ]

        response = model_with_tools.invoke(messages)

        return {"messages": messages + [response]}

    response = model_with_tools.invoke(state["messages"])

    return {"messages": [response]}


MAX_TOOL_CALLS = 10

tools_by_name = {tool.name: tool for tool in tools}


def execute_tools(state: State):
    """Execute requested tool calls within the remaining investigation budget.

    Return a ToolMessage for every requested call, including rejected
    and skipped calls, to preserve conversation consistency.
    """
    last_message = state["messages"][-1]
    tool_calls = last_message.tool_calls

    executed = 0
    remaining = MAX_TOOL_CALLS - state["tool_call_count"]
    messages = []

    for call in tool_calls:
        call_name = call["name"]
        # "error" becomes Anthropic's is_error on the tool result, and shows as an error in traces
        status = "error"

        if executed >= remaining:
            result = "Tool call skipped: investigation budget exhausted."

        else:
            tool = tools_by_name.get(call_name)
            executed += 1
            if tool is None:
                result = f"Unknown tool: {call_name}. Use an available tool."
            else:
                try:
                    result = tool.invoke(call["args"])
                    status = "success"
                except ValidationError as exc:
                    result = f"Invalid tool arguments. Correct them and try again.\n{exc}"

        messages.append(
            ToolMessage(
                # Text as is; JSON only for data (dicts, lists), so the model reads plain text
                content=result
                if isinstance(result, str)
                else json.dumps(result, ensure_ascii=False),
                name=call_name,
                tool_call_id=call["id"],
                status=status,
            )
        )

    return {
        "messages": messages,
        "tool_call_count": executed,
    }


def finalize(state: State, model: BaseChatModel, prompts: dict[str, str]):
    """Convert the investigation history into a structured assessment.

    Use collected evidence to assess each obligation without
    performing additional tool calls. Evidence verification and
    compliance status derivation are handled by the compliance API.
    """
    # The history goes in as text, not as the agent's own messages: this call binds no tools, and
    # Claude rejects (400) a request whose history holds thinking blocks made with another tool
    # list (preserved-thinking check, Opus 5.5) and may reject tool blocks without tools defined
    messages = [
        HumanMessage(content=f"{transcript(state['messages'])}\n\n{prompts['finalize']}"),
    ]

    structured_model = model.with_structured_output(
        FinalAssessment,
        method="json_schema",
    )
    result = invoke_with_repair(
        structured_model,
        messages,
        node_name="Final assessment",
    )

    return {"final": result}


def transcript(messages: list) -> str:
    """The investigation as plain text: the opening, every agent turn's text and tool calls, and
    every tool result verbatim (chunk ids and text intact, so quotes can be copied exactly).
    The system prompt and the model's thinking are left out."""
    parts = []
    for message in messages:
        if isinstance(message, ToolMessage):
            parts.append(f"[{message.name} result]\n{message.content}")
        elif isinstance(message, AIMessage):
            calls = [f"{call['name']}({json.dumps(call['args'], ensure_ascii=False)})"
                     for call in message.tool_calls]  # fmt: skip
            parts.append("[agent]\n" + "\n".join(filter(None, [message.text, *calls])))
        elif isinstance(message, HumanMessage):
            parts.append(message.text)
    return "\n\n".join(parts)


def invoke_with_repair(structured_model, messages, node_name: str):
    """Invoke a structured model with repair on invalid output.

    If the first attempt fails, the model is prompted to correct its output
    and invoked again. If the second attempt fails, a JobFailed is raised.
    """
    try:
        return structured_model.invoke(messages)

    except OutputParserException as exc:
        repair_messages = messages + [
            HumanMessage(content=f"Your previous output was invalid. Correct it.\n{exc}")
        ]
        try:
            return structured_model.invoke(repair_messages)
        except OutputParserException as repair_exc:
            # Not retried (owner decision D3): another attempt would pay for the whole run again
            # for the same kind of output, unlike a network or API failure
            raise JobFailed(
                f"{node_name} failed after one repair attempt",
                "invalid_model_output",
                retryable=False,
            ) from repair_exc
