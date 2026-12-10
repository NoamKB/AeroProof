"""The assessment agent's contract, with the scripted model and the fake API (M5 done-when).

The contract (agreed 2026-12-10), the only thing these tests rely on:
- `worker.agent.graph.build_graph(model)` returns a compiled LangGraph graph.
- `graph.invoke({"requirement": {...}})` takes the job's requirement (id, ref, topic, text,
  language) and returns a state whose "final" is a FinalAssessment.
- Model calls, in order: one structured Decomposition; agent turns with the three tools bound
  (search(query), read_section(chunk_id), follow_reference(ref, from_chunk=None)), a turn
  without tool calls meaning done; one structured FinalAssessment.
- At most 10 tool calls in all. One repair attempt for an invalid structured output; a second
  failure raises JobFailed with error_code "invalid_model_output".
The state, the nodes and the routing inside are free.

Skipped until worker/agent/graph.py exists.
"""

import httpx2
import pytest
from fakes import FakeApi, ScriptedModel, Structured, finish, tool_calls
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from worker import api
from worker.agent.schemas import Decomposition, FinalAssessment
from worker.errors import JobFailed

graph_module = pytest.importorskip("worker.agent.graph")

REQUIREMENT = {
    "id": 3,
    "ref": "EVAL-FUEL-01",
    "topic": "Fuel",
    "text": "The operator shall require a final reserve fuel of at least 30 minutes, and shall "
    "record the planned fuel in the operational flight plan.",
    "language": "en",
}
RESERVE = "Final reserve fuel of at least 30 minutes"
RECORD = "Record the planned fuel in the operational flight plan"


@pytest.fixture
def fake_api(monkeypatch) -> FakeApi:
    fake = FakeApi()
    client = httpx2.Client(transport=httpx2.MockTransport(fake.handle), base_url="http://api")
    monkeypatch.setattr(api, "api_client", lambda: client)
    return fake


def decomposition(*obligations: str) -> Structured:
    return Structured(Decomposition, {"obligations": list(obligations)})


def final(*obligations: dict, fix: str | None = None) -> Structured:
    return Structured(
        FinalAssessment,
        {"obligations": list(obligations), "rationale": "Because.", "suggested_fix": fix},
    )


def assessed(text: str, label: str, *quotes: tuple[int, str]) -> dict:
    return {
        "text": text,
        "label": label,
        "quotes": [{"chunk_id": c, "quote": q} for c, q in quotes],
    }


def run(script: list) -> tuple[FinalAssessment, ScriptedModel]:
    model = ScriptedModel(script=script)
    state = graph_module.build_graph(model).invoke({"requirement": REQUIREMENT})
    return state["final"], model


def tool_results(model: ScriptedModel, agent_turn: int) -> list[str]:
    """The tool results the model saw in its nth agent call (0 = first)."""
    messages = [m for kind, m in model.calls if kind == "agent"][agent_turn]
    return [m.content for m in messages if isinstance(m, ToolMessage)]


# --- the happy path: E1 + E2 + E3 + E4 ---------------------------------------------------------


def test_search_then_finish(fake_api):
    covered = assessed(RESERVE, "covered", (11, "not less than 30 minutes of flight"))
    result, model = run(
        [
            decomposition(RESERVE),
            tool_calls(("search", {"query": "final reserve fuel minutes"})),
            finish(),
            final(covered),
        ]
    )

    assert model.kinds == ["Decomposition", "agent", "agent", "FinalAssessment"]
    assert sorted(model.bound_tools) == ["follow_reference", "read_section", "search"]
    assert fake_api.calls == [("search", "final reserve fuel minutes")]
    # The agent saw the requirement and its obligations, then the search result with its chunk id
    first_turn = str([m.content for m in model.calls[1][1]])
    assert REQUIREMENT["text"] in first_turn and RESERVE in first_turn
    [result_text] = tool_results(model, 1)
    assert "30 minutes" in result_text and "11" in result_text
    assert result == FinalAssessment.model_validate(final(covered).data)


def test_finish_at_once_still_finalizes(fake_api):
    # The agent may decide it needs no tool: finalize still runs, nothing is searched
    result, model = run([decomposition(RESERVE), finish(), final(assessed(RESERVE, "not_found"))])

    assert model.kinds == ["Decomposition", "agent", "FinalAssessment"]
    assert fake_api.calls == []
    assert result.obligations[0].label == "not_found"


# --- the three tools: E2 -----------------------------------------------------------------------


def test_follow_reference(fake_api):
    _, model = run(
        [
            decomposition(RECORD),
            tool_calls(("search", {"query": "fuel record kept"})),
            tool_calls(("follow_reference", {"ref": "Part A 8.4.b"})),
            finish(),
            final(assessed(RECORD, "covered", (21, "recorded in the operational flight plan"))),
        ]
    )

    assert fake_api.calls == [("search", "fuel record kept"), ("follow_reference", "Part A 8.4.b")]
    [section] = tool_results(model, 2)[-1:]
    assert "operational flight plan" in section and "21" in section


def test_contradiction_check_reads_the_whole_section(fake_api):
    _, model = run(
        [
            decomposition(RESERVE),
            tool_calls(("search", {"query": "final reserve fuel minutes"})),
            tool_calls(("read_section", {"chunk_id": 11})),
            finish(),
            final(assessed(RESERVE, "contradicted", (12, "may be reduced to 20 minutes"))),
        ]
    )

    assert fake_api.tools == ["search", "read_section"]
    section = tool_results(model, 2)[-1]
    assert "reduced to 20 minutes" in section  # the exception in 8.3.b, next to the evidence


@pytest.mark.parametrize(
    "call",
    [
        ("search", {"query": "crew rest helicopter"}),  # no result at all
        ("follow_reference", {"ref": "Part A 9.9"}),  # a reference that leads nowhere
        ("read_section", {"chunk_id": 999}),  # an id the model made up: the API answers 404
    ],
    ids=["no-search-results", "reference-not-found", "unknown-chunk"],
)
def test_nothing_found_is_told_to_the_model(fake_api, call):
    # Not an error for the job: the model reads why, and the graph goes on
    result, model = run(
        [
            decomposition(RESERVE),
            tool_calls(call),
            finish(),
            final(assessed(RESERVE, "not_found")),
        ]
    )

    [message] = tool_results(model, 1)
    assert message.strip()  # something the model can act on, never empty
    assert result.obligations[0].label == "not_found"


# --- the loop bound: E3 ------------------------------------------------------------------------


def test_at_most_10_tool_calls(fake_api):
    # The model never says it is done: after the 10th call the graph stops asking it (agreed
    # design: routing goes straight to finalize), so the script holds exactly 10 search turns
    searches = [tool_calls(("search", {"query": f"fuel reserve {i}"})) for i in range(10)]
    _, model = run([decomposition(RESERVE), *searches, final(assessed(RESERVE, "not_found"))])

    assert len(fake_api.calls) == 10
    assert model.kinds == ["Decomposition", *["agent"] * 10, "FinalAssessment"]


def test_the_cap_counts_every_call_of_a_turn(fake_api):
    # Parallel tool calls in one turn count one by one: never 12 because the last turn had 3
    nine = [tool_calls(("search", {"query": f"fuel reserve {i}"})) for i in range(9)]
    three = tool_calls(*[("search", {"query": f"fuel minutes {i}"}) for i in range(3)])
    _, model = run([decomposition(RESERVE), *nine, three, final(assessed(RESERVE, "not_found"))])

    assert len(fake_api.calls) == 10  # 9 + the first of the last 3; the other 2 are skipped
    assert model.kinds == ["Decomposition", *["agent"] * 10, "FinalAssessment"]


# --- structured output and schema repair: E1 + E4 ------------------------------------------------


def test_finalize_reads_the_investigation_as_text(fake_api):
    # Claude rejects replaying thinking blocks under another tool list (finalize binds none), so
    # finalize gets one text message: tool calls and results verbatim, thinking left out
    thinking_turn = AIMessage(
        content=[
            {"type": "thinking", "thinking": "SECRET-REASONING", "signature": "sig"},
            {"type": "text", "text": "Searching the fuel policy."},
        ],
        tool_calls=[
            {"name": "search", "args": {"query": "final reserve fuel minutes"}, "id": "t1"}
        ],
    )
    _, model = run(
        [decomposition(RESERVE), thinking_turn, finish(), final(assessed(RESERVE, "not_found"))]
    )

    [(kind, messages)] = [call for call in model.calls if call[0] == "FinalAssessment"]
    assert all(isinstance(m, HumanMessage) for m in messages)
    text = "\n".join(m.content for m in messages)
    assert REQUIREMENT["text"] in text and RESERVE in text
    assert 'search({"query": "final reserve fuel minutes"})' in text
    assert '"chunk_id": 11' in text and "not less than 30 minutes of flight" in text
    assert "Searching the fuel policy." in text and "SECRET-REASONING" not in text


def test_invalid_final_output_is_repaired_once(fake_api):
    invalid = final({"text": RESERVE, "label": "probably"})  # not a label
    valid = final(assessed(RESERVE, "not_found"))

    result, model = run([decomposition(RESERVE), finish(), invalid, valid])

    assert model.kinds == ["Decomposition", "agent", "FinalAssessment", "FinalAssessment"]
    assert result.obligations[0].label == "not_found"


@pytest.mark.parametrize("stage", ["decompose", "finalize"])
def test_second_invalid_output_fails_the_job(fake_api, stage):
    if stage == "decompose":
        bad = Structured(Decomposition, {"obligations": []})  # at least one
        script = [bad, bad]
    else:
        bad = final({"text": RESERVE, "label": "probably"})
        script = [decomposition(RESERVE), finish(), bad, bad]

    with pytest.raises(JobFailed) as excinfo:
        run(script)

    assert excinfo.value.error_code == "invalid_model_output"
