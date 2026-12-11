"""Simple RAG baseline (M6, spec §9): one search, one model call. Evaluation only (decisions A24).

What it shares with the agent, so the comparison measures only the agentic part: the model
(chat_model), the search tool (the same hybrid retrieval and top_k), the output schema
(FinalAssessment, with the same one-repair rule), and everything after it (the job posts the
finding; compliance-api verifies the quotes and derives the status). What it lacks: decomposition
as its own step, a choice of queries, read_section, follow_reference and a second look.

Graph: retrieve (search with the requirement text as the query) → answer (one structured call
over the results). The state has the keys the job reads: `final` and `tool_call_count`.
"""

import json
import operator
from functools import partial
from typing import Annotated, NotRequired, TypedDict

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.graph import END, START, StateGraph

from worker.agent.nodes import invoke_with_repair
from worker.agent.prompts import load_prompts
from worker.agent.schemas import FinalAssessment
from worker.agent.state import Requirement
from worker.agent.tools import search


class BaselineState(TypedDict):
    requirement: Requirement
    results: NotRequired[str]  # the search tool's result, as the agent would see it
    tool_call_count: Annotated[int, operator.add]
    final: NotRequired[FinalAssessment]


def retrieve(state: BaselineState):
    """One search, with the requirement text as the query (no rewriting: that is the agent's)."""
    result = search.invoke({"query": state["requirement"]["text"]})
    # The same text the agent's tool message carries (nodes.execute_tools)
    content = result if isinstance(result, str) else json.dumps(result, ensure_ascii=False)
    return {"results": content, "tool_call_count": 1}


def answer(state: BaselineState, model: BaseChatModel, prompts: dict[str, str]):
    """One structured call: obligations, labels, quotes, rationale and fix from the results."""
    requirement = state["requirement"]
    messages = [
        SystemMessage(content=prompts["answer"]),
        HumanMessage(
            content=prompts["context"].format(
                ref=requirement["ref"],
                topic=requirement["topic"],
                text=requirement["text"],
                results=state["results"],
            )
        ),
    ]
    structured_model = model.with_structured_output(FinalAssessment, method="json_schema")
    result = invoke_with_repair(structured_model, messages, node_name="Baseline assessment")
    return {"final": result}


def build_baseline_graph(model, prompt_version: str = "baseline_v1"):
    prompts = load_prompts(prompt_version)
    builder = StateGraph(BaselineState)
    builder.add_node("retrieve", retrieve)
    builder.add_node("answer", partial(answer, model=model, prompts=prompts))
    builder.add_edge(START, "retrieve")
    builder.add_edge("retrieve", "answer")
    builder.add_edge("answer", END)
    return builder.compile()
