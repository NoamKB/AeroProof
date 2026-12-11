"""The assess_requirement job end to end, with the scripted model and the fake API (M5).

The graph runs unchanged; only the chat model (scripted) and compliance-api (FakeApi) are fakes.
Covers what the job adds around the graph: the finding it posts, the metadata every model and
tool call carries into Langfuse (spec §5), and which failures are retried (D3).
"""

import httpx2
import pytest
from fakes import FakeApi, ScriptedModel, Structured, finish, tool_calls
from langchain_core.callbacks import BaseCallbackHandler

from worker import api, jobs
from worker.agent.prompts import PROMPT_VERSION
from worker.agent.schemas import Decomposition, FinalAssessment
from worker.config import get_settings
from worker.errors import JobFailed

RESERVE = "Final reserve fuel of at least 30 minutes"
PAYLOAD = {
    "run_id": 5,
    "run_item_id": 7,
    "requirement": {
        "id": 3,
        "ref": "EVAL-FUEL-01",
        "topic": "Fuel",
        "text": "The operator shall require a final reserve fuel of at least 30 minutes.",
        "language": "en",
    },
}
QUOTE = {"chunk_id": 11, "quote": "not less than 30 minutes of flight"}
COVERED = {"text": RESERVE, "label": "covered", "quotes": [QUOTE], "queries": ["reserve fuel"]}


def job(payload=PAYLOAD) -> dict:
    return {"job_type": "assess_requirement", "job_id": "a-1", "payload": payload}


def happy_script() -> list:
    return [
        Structured(Decomposition, {"obligations": [RESERVE]}),
        tool_calls(("search", {"query": "final reserve fuel minutes"})),
        finish(),
        Structured(FinalAssessment, {"obligations": [COVERED], "rationale": "OM-A 8.3.a."}),
    ]


@pytest.fixture
def fake_api(monkeypatch) -> FakeApi:
    fake = FakeApi()
    client = httpx2.Client(transport=httpx2.MockTransport(fake.handle), base_url="http://api")
    monkeypatch.setattr(api, "api_client", lambda: client)
    return fake


@pytest.fixture
def model(monkeypatch):
    """Install a scripted model as the job's chat model; untraced unless a test says otherwise."""

    def install(script: list) -> ScriptedModel:
        scripted = ScriptedModel(script=script)
        monkeypatch.setattr(jobs, "chat_model", lambda: scripted)
        return scripted

    monkeypatch.setattr(jobs, "tracing_handler", lambda: None)
    return install


class RecordingHandler(BaseCallbackHandler):
    """Stands in for Langfuse's handler: records the metadata of every model and tool call."""

    last_trace_id = "trace-1"

    def __init__(self):
        self.events: list[tuple[str, dict]] = []

    def on_chat_model_start(self, serialized, messages, *, metadata=None, **kwargs):
        self.events.append(("model", metadata or {}))

    def on_tool_start(self, serialized, input_str, *, metadata=None, **kwargs):
        self.events.append(("tool", metadata or {}))


def test_the_job_posts_the_agents_finding(fake_api, model):
    model(happy_script())

    jobs.run_job(job())

    [(run_item_id, body)] = fake_api.findings
    assert run_item_id == 7
    assert body["obligations"] == [COVERED]
    assert body["rationale"] == "OM-A 8.3.a." and body["suggested_fix"] is None
    assert body["model"] == get_settings().chat_model
    assert body["prompt_version"] == PROMPT_VERSION == "assess_v2"
    assert body["trace_id"] is None  # untraced


def test_every_model_and_tool_call_carries_the_run_metadata(fake_api, model, monkeypatch):
    monkeypatch.setattr(get_settings(), "langfuse_tracing_environment", "production")
    handler = RecordingHandler()
    monkeypatch.setattr(jobs, "tracing_handler", lambda: handler)
    model(happy_script())

    jobs.run_job(job())

    kinds = [kind for kind, _ in handler.events]
    assert kinds.count("model") == 2 and kinds.count("tool") == 1  # 2 agent turns, 1 search
    for _, metadata in handler.events:
        assert metadata["run_id"] == 5 and metadata["requirement_id"] == 3
        assert metadata["prompt_version"] == "assess_v2"
        assert metadata["langfuse_session_id"] == "production-run-5"  # prefixed: ids repeat
    [(_, body)] = fake_api.findings
    assert body["trace_id"] == "trace-1"  # the finding links to its trace (spec §7)


def test_invalid_output_after_the_repair_is_not_retried(fake_api, model):
    bad = Structured(Decomposition, {"obligations": []})  # at least one is required
    model([bad, bad])

    with pytest.raises(JobFailed) as excinfo:
        jobs.run_job(job())

    assert excinfo.value.error_code == "invalid_model_output"
    assert excinfo.value.retryable is False
    assert fake_api.findings == []


def test_an_api_outage_is_retried(model, monkeypatch):
    unavailable = httpx2.MockTransport(lambda request: httpx2.Response(503, json={}))
    client = httpx2.Client(transport=unavailable, base_url="http://api")
    monkeypatch.setattr(api, "api_client", lambda: client)
    model(happy_script())

    with pytest.raises(JobFailed) as excinfo:
        jobs.run_job(job())

    assert excinfo.value.error_code == "api_error" and excinfo.value.retryable is True


def test_the_baseline_searches_once_and_answers_in_one_call(fake_api, model, monkeypatch):
    """ASSESS_PROMPT_VERSION=baseline_v1 (M6): one search with the requirement text, one
    structured call over its results, the same finding body as the agent's."""
    monkeypatch.setattr(get_settings(), "assess_prompt_version", "baseline_v1")
    scripted = model(
        [Structured(FinalAssessment, {"obligations": [COVERED], "rationale": "OM-A 8.3.a."})]
    )

    jobs.run_job(job())

    assert fake_api.calls == [("search", PAYLOAD["requirement"]["text"])]
    assert scripted.kinds == ["FinalAssessment"]  # no decompose, no agent turn
    [(_, messages)] = scripted.calls
    assert "chunk_id" in messages[-1].content  # the search results are in the prompt
    [(run_item_id, body)] = fake_api.findings
    assert run_item_id == 7 and body["obligations"] == [COVERED]
    assert body["prompt_version"] == "baseline_v1"


def test_the_baseline_carries_the_same_trace_metadata(fake_api, model, monkeypatch):
    monkeypatch.setattr(get_settings(), "assess_prompt_version", "baseline_v1")
    monkeypatch.setattr(get_settings(), "langfuse_tracing_environment", "evaluation")
    handler = RecordingHandler()
    monkeypatch.setattr(jobs, "tracing_handler", lambda: handler)
    model([Structured(FinalAssessment, {"obligations": [COVERED], "rationale": "OM-A 8.3.a."})])

    jobs.run_job(job())

    # The scripted structured call is a plain runnable (no chat-model event); the search is a tool
    assert [kind for kind, _ in handler.events] == ["tool"]
    for _, metadata in handler.events:
        assert metadata["prompt_version"] == "baseline_v1"
        assert metadata["langfuse_session_id"] == "evaluation-run-5"
