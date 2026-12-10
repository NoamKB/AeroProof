import operator
from typing import Annotated, NotRequired, TypedDict

from langchain_core.messages import AnyMessage
from langgraph.graph.message import add_messages

from worker.agent.schemas import FinalAssessment


class Requirement(TypedDict):
    id: int
    ref: str
    topic: str
    text: str
    language: str


class State(TypedDict):
    requirement: Requirement
    obligations: NotRequired[list[str]]
    messages: Annotated[list[AnyMessage], add_messages]
    tool_call_count: Annotated[int, operator.add]
    final: NotRequired[FinalAssessment]
