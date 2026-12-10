from functools import partial

from langgraph.graph import END, START, StateGraph

from worker.agent.nodes import (
    MAX_TOOL_CALLS,
    agent,
    decompose,
    execute_tools,
    finalize,
)
from worker.agent.prompts import PROMPT_VERSION, load_prompts
from worker.agent.state import State

# LangGraph's step limit for one run: decompose, at most MAX_TOOL_CALLS rounds of agent +
# execute_tools, one last agent turn, finalize; plus a margin. Follows the budget if it changes.
RECURSION_LIMIT = 2 * MAX_TOOL_CALLS + 5


def build_graph(model, prompt_version: str = PROMPT_VERSION):
    """Build and compile the assessment workflow.

    Connect decomposition, iterative investigation, and final
    assessment, with conditional routing and a bounded tool budget.
    """
    prompts = load_prompts(prompt_version)
    builder = StateGraph(State)
    # Register nodes
    builder.add_node("decompose", partial(decompose, model=model, prompts=prompts))
    builder.add_node("agent", partial(agent, model=model, prompts=prompts))
    builder.add_node("execute_tools", execute_tools)
    builder.add_node("finalize", partial(finalize, model=model, prompts=prompts))

    # Fixed edges
    builder.add_edge(START, "decompose")
    builder.add_edge("decompose", "agent")
    builder.add_edge("finalize", END)

    # Conditional edges
    builder.add_conditional_edges(
        "agent",
        route_after_agent,
        {
            "execute_tools": "execute_tools",
            "finalize": "finalize",
        },
    )
    builder.add_conditional_edges(
        "execute_tools", route_after_tools, {"agent": "agent", "finalize": "finalize"}
    )

    return builder.compile().with_config(recursion_limit=RECURSION_LIMIT)


def route_after_agent(state: State) -> str:
    last_message = state["messages"][-1]
    if last_message.tool_calls:
        return "execute_tools"

    return "finalize"


def route_after_tools(state: State) -> str:
    if state["tool_call_count"] >= MAX_TOOL_CALLS:
        return "finalize"

    return "agent"
