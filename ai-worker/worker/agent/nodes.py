import json

from langchain_core.exceptions import OutputParserException
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage
from pydantic import ValidationError

from worker.agent.schemas import Decomposition, FinalAssessment
from worker.agent.state import State
from worker.agent.tools import tools
from worker.errors import JobFailed


def decompose(state: State, model: BaseChatModel):
    requirement = state["requirement"]
    requirement_text = (
        f"Reference: {requirement['ref']}\n"
        f"Topic: {requirement['topic']}\n"
        f"Requirement: {requirement['text']}"
    )
    messages = [
        SystemMessage(
            content="You are an expert regulatory compliance analyst. "
            "Break the regulatory requirement into independent, "
            "checkable obligations."
        ),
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


def agent(state: State, model: BaseChatModel):
    # allow the model to know about the available tools
    model_with_tools = model.bind_tools(tools)

    if not state["messages"]:
        # If there are no messages, we need to start the conversation with the model
        messages = [
            SystemMessage(
                content="You are an expert regulatory compliance analyst. "
                "Investigate the operator's manuals using the available tools. "
                "Gather evidence for each obligation, including supporting "
                "and contradicting evidence. "
                "Stop when you have gathered sufficient evidence."
            ),
            HumanMessage(
                content=(
                    f"Requirement: {state['requirement']['text']}\n"
                    f"Obligations: {state['obligations']}"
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


def finalize(state: State, model: BaseChatModel):
    messages = state["messages"] + [
        HumanMessage(
            content=(
                "The investigation is complete. "
                "Assess each obligation using only the collected evidence. "
                "Return one assessment per obligation, preserving its original "
                "text and order. "
                "Use exact quotes from tool results with their chunk IDs. "
                "Label an obligation as covered when the evidence supports it, "
                "contradicted when the evidence is incompatible with it, "
                "and not_found when sufficient evidence was not found. "
                "Provide a suggested fix only when an obligation is not covered."
            )
        )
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
            raise JobFailed(
                f"{node_name} failed after one repair attempt",
                "invalid_model_output",
            ) from repair_exc
