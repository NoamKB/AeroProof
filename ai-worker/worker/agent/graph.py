from functools import partial

from langgraph.graph import END, START, StateGraph

from worker.agent.nodes import (
    MAX_TOOL_CALLS,
    agent,
    decompose,
    execute_tools,
    finalize,
)
from worker.agent.state import State


def build_graph(model):
    builder = StateGraph(State)
    # Register nodes
    builder.add_node("decompose", partial(decompose, model=model))
    builder.add_node("agent", partial(agent, model=model))
    builder.add_node("execute_tools", execute_tools)
    builder.add_node("finalize", partial(finalize, model=model))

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

    return builder.compile()


def route_after_agent(state: State) -> str:
    last_message = state["messages"][-1]
    if last_message.tool_calls:
        return "execute_tools"

    return "finalize"


def route_after_tools(state: State) -> str:
    if state["tool_call_count"] >= MAX_TOOL_CALLS:
        return "finalize"

    return "agent"
