"""The investigation loop's two nodes (E3), called directly before the graph wires them.

These tests target the node functions themselves: agent(state, model, prompts) and
execute_tools(state).
They apply each node's update to the state the way the graph's reducers would (add_messages for
messages, a sum for tool_call_count), so a sequence of calls behaves like graph steps. Routing and
the graph itself are covered by test_agent_contract.py once E3 is wired.
"""

import json

import httpx2
import pytest
from fakes import FakeApi, ScriptedModel, finish, tool_calls
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langgraph.graph.message import add_messages

from worker import api
from worker.agent.nodes import MAX_TOOL_CALLS, agent, execute_tools
from worker.agent.prompts import load_prompts
from worker.errors import JobFailed

REQUIREMENT = {
    "id": 3,
    "ref": "EVAL-FUEL-01",
    "topic": "Fuel",
    "text": "The operator shall require a final reserve fuel of at least 30 minutes.",
    "language": "en",
}
OBLIGATIONS = ["Final reserve fuel of at least 30 minutes", "Reserve fuel is planned"]
PROMPTS = load_prompts()


@pytest.fixture
def fake_api(monkeypatch) -> FakeApi:
    fake = FakeApi()
    client = httpx2.Client(transport=httpx2.MockTransport(fake.handle), base_url="http://api")
    monkeypatch.setattr(api, "api_client", lambda: client)
    return fake


def start(messages: list | None = None, count: int = 0) -> dict:
    return {
        "requirement": REQUIREMENT,
        "obligations": OBLIGATIONS,
        "messages": messages or [],
        "tool_call_count": count,
    }


def apply(state: dict, update: dict) -> dict:
    """What the graph does with a node's update: the reducers of State."""
    merged = dict(state)
    if "messages" in update:
        merged["messages"] = add_messages(state["messages"], update["messages"])
    if "tool_call_count" in update:
        merged["tool_call_count"] = state["tool_call_count"] + update["tool_call_count"]
    return merged


def turn(*calls: tuple[str, dict], count: int = 0) -> dict:
    """A state whose last message is an agent turn calling these tools."""
    return start([HumanMessage("investigate"), tool_calls(*calls)], count)


def results(update: dict) -> list[ToolMessage]:
    assert all(isinstance(m, ToolMessage) for m in update["messages"])
    return update["messages"]


# --- agent() -----------------------------------------------------------------------------------


def test_the_first_turn_opens_the_conversation():
    model = ScriptedModel(script=[tool_calls(("search", {"query": "final reserve fuel"}))])

    update = agent(start(), model, PROMPTS)

    system, opening, response = update["messages"]
    assert isinstance(system, SystemMessage) and isinstance(opening, HumanMessage)
    assert REQUIREMENT["text"] in opening.content
    assert all(obligation in opening.content for obligation in OBLIGATIONS)
    assert response.tool_calls[0]["name"] == "search"
    assert sorted(model.bound_tools) == ["follow_reference", "read_section", "search"]
    assert model.calls[0][1] == [system, opening]  # the model saw exactly the opening


def test_later_turns_send_the_whole_history_and_add_only_the_answer(fake_api):
    model = ScriptedModel(
        script=[tool_calls(("search", {"query": "final reserve fuel minutes"})), finish()]
    )
    state = apply(start(), agent(start(), model, PROMPTS))
    state = apply(state, execute_tools(state))
    before = list(state["messages"])

    update = agent(state, model, PROMPTS)

    assert [type(m) for m in model.calls[1][1]] == [type(m) for m in before]
    assert [m.content for m in model.calls[1][1]] == [m.content for m in before]
    [answer] = update["messages"]  # the opening is not repeated
    assert isinstance(answer, AIMessage) and not answer.tool_calls


# --- execute_tools(): dispatch and messages ----------------------------------------------------


def test_each_call_runs_its_tool_and_gets_its_own_answer(fake_api):
    state = turn(
        ("search", {"query": "final reserve fuel minutes"}),
        ("read_section", {"chunk_id": 11}),
        ("follow_reference", {"ref": "Part A 8.4.b", "from_chunk": 11}),
    )
    call_ids = [call["id"] for call in state["messages"][-1].tool_calls]

    update = execute_tools(state)

    messages = results(update)
    assert [m.tool_call_id for m in messages] == call_ids  # every tool_use gets its tool_result
    assert [m.name for m in messages] == ["search", "read_section", "follow_reference"]
    assert all(m.status == "success" for m in messages)
    assert fake_api.calls == [
        ("search", "final reserve fuel minutes"),
        ("read_section", 11),
        ("follow_reference", "Part A 8.4.b"),
    ]
    assert update["tool_call_count"] == 3


def test_evidence_keeps_its_chunk_ids(fake_api):
    update = execute_tools(
        turn(
            ("search", {"query": "final reserve fuel minutes"}),
            ("read_section", {"chunk_id": 11}),
        )
    )

    searched, section = (json.loads(m.content) for m in results(update))
    assert searched[0]["chunk_id"] == 11 and "30 minutes" in searched[0]["text"]
    by_id = {chunk["chunk_id"]: chunk["text"] for chunk in section["chunks"]}
    assert "reduced to 20 minutes" in by_id[12]  # the exception, citable by its own id


def test_nothing_found_and_rejected_calls_are_told_to_the_model(fake_api):
    update = execute_tools(
        turn(
            ("search", {"query": "crew rest helicopter"}),  # no results
            ("read_section", {"chunk_id": 999}),  # 404 chunk_not_found
            ("follow_reference", {"ref": "Part A 9.9"}),  # found: false
        )
    )

    empty, rejected, not_found = (m.content for m in results(update))
    assert empty.strip() and not empty.startswith('"')  # plain text, not a JSON-quoted string
    assert "chunk_not_found" in rejected and '"found": false' in not_found
    assert all(m.status == "success" for m in results(update))  # answers, not failed calls
    assert update["tool_call_count"] == 3


@pytest.mark.parametrize(
    "call",
    [
        ("delete_manual", {"chunk_id": 11}),  # not one of the three tools
        ("read_section", {"chunk_id": "eleven"}),  # wrong type
        ("search", {}),  # argument missing
    ],
    ids=["unknown-tool", "wrong-type", "missing-argument"],
)
def test_a_call_that_cannot_run_is_answered_and_counted(fake_api, call):
    update = execute_tools(turn(call))

    [message] = results(update)
    assert message.content.strip() and message.tool_call_id
    assert message.status == "error"  # is_error for the model, an error in the trace
    assert fake_api.calls == []  # nothing reached the API
    assert update["tool_call_count"] == 1  # but it used one call of the budget


# --- execute_tools(): the budget ---------------------------------------------------------------


@pytest.mark.parametrize("used, executed", [(9, 1), (8, 2), (10, 0)])
def test_calls_past_the_budget_are_skipped_not_run(fake_api, used, executed):
    calls = [("search", {"query": f"final reserve fuel {i}"}) for i in range(3)]

    update = execute_tools(turn(*calls, count=used))

    messages = results(update)
    assert len(messages) == 3  # every call still gets an answer (the API requires it)
    assert len(fake_api.calls) == executed
    assert update["tool_call_count"] == executed  # skipped calls do not count
    assert all("budget" in m.content and m.status == "error" for m in messages[executed:])
    assert all(m.status == "success" for m in messages[:executed])
    assert used + update["tool_call_count"] <= MAX_TOOL_CALLS


def test_ten_single_calls_reach_the_cap_exactly(fake_api):
    state = start(count=0)
    for i in range(MAX_TOOL_CALLS + 2):
        state = apply(state, {"messages": [tool_calls(("search", {"query": f"fuel reserve {i}"}))]})
        state = apply(state, execute_tools(state))

    assert state["tool_call_count"] == MAX_TOOL_CALLS
    assert len(fake_api.calls) == MAX_TOOL_CALLS


# --- execute_tools(): failures -----------------------------------------------------------------


def test_an_infrastructure_failure_fails_the_job(monkeypatch):
    unavailable = httpx2.MockTransport(lambda request: httpx2.Response(503, json={}))
    client = httpx2.Client(transport=unavailable, base_url="http://api")
    monkeypatch.setattr(api, "api_client", lambda: client)

    with pytest.raises(JobFailed) as excinfo:
        execute_tools(turn(("search", {"query": "final reserve fuel"})))

    assert excinfo.value.error_code == "api_error"  # retried later, not told to the model
