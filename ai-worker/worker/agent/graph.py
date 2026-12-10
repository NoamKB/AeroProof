from functools import partial

from langgraph.graph import END, START, StateGraph

from worker.agent.nodes import decompose
from worker.agent.state import State


def build_graph(model):
    builder = StateGraph(State)
    builder.add_node(
        "decompose",
        partial(decompose, model=model),
    )
    builder.add_edge(START, "decompose")
    builder.add_edge("decompose", END)
    return builder.compile()
