"""The agent's three tools (E2), called directly against the fake compliance-api.

What the model sees matters as much as what the tools do: the schemas sent to the API, a
non-empty answer when nothing is found, and a rejected call that comes back as data instead of
an exception. A transient API failure must still fail the job (it is retried), never reach the
model as "nothing found".
"""

import httpx2
import pytest
from fakes import FakeApi
from langchain_anthropic.chat_models import convert_to_anthropic_tool

from worker import api
from worker.agent.tools import follow_reference, read_section, search, tools
from worker.errors import JobFailed


@pytest.fixture
def fake_api(monkeypatch) -> tuple[FakeApi, list[httpx2.Request]]:
    """The contract tests' fake API, plus every request it received."""
    fake = FakeApi()
    requests: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        requests.append(request)
        return fake.handle(request)

    client = httpx2.Client(transport=httpx2.MockTransport(handler), base_url="http://api")
    monkeypatch.setattr(api, "api_client", lambda: client)
    return fake, requests


def test_the_schemas_sent_to_the_model():
    schemas = {t["name"]: t for t in map(convert_to_anthropic_tool, tools)}

    assert {name: s["input_schema"]["required"] for name, s in schemas.items()} == {
        "search": ["query"],
        "read_section": ["chunk_id"],
        "follow_reference": ["ref"],  # from_chunk is optional
    }
    assert "from_chunk" in schemas["follow_reference"]["input_schema"]["properties"]
    assert all(s["description"].strip() for s in schemas.values())


def test_search_returns_results_with_chunk_ids(fake_api):
    results = search.invoke({"query": "final reserve fuel minutes"})

    assert results[0]["chunk_id"] == 11 and "30 minutes" in results[0]["text"]


def test_an_empty_search_tells_the_model(fake_api):
    answer = search.invoke({"query": "crew rest helicopter"})

    assert isinstance(answer, str) and answer.strip()  # never [] or ""


def test_a_rejected_call_comes_back_as_data(fake_api):
    answer = read_section.invoke({"chunk_id": 999})  # the API answers 404 chunk_not_found

    assert answer["error"] == "chunk_not_found" and answer["message"]


@pytest.mark.parametrize(
    "args, sent",
    [
        ({"ref": "Part A 8.4.b", "from_chunk": 11}, "ref=Part+A+8.4.b&from=11"),
        ({"ref": "Part A 8.4.b"}, "ref=Part+A+8.4.b"),  # no from at all, not from=None
    ],
    ids=["with-from-chunk", "without"],
)
def test_follow_reference_passes_from_chunk(fake_api, args, sent):
    _, requests = fake_api

    section = follow_reference.invoke(args)

    assert section["found"] is True and section["chunks"][0]["chunk_id"] == 21
    assert requests[0].url.query.decode() == sent


def test_a_transient_failure_fails_the_job(monkeypatch):
    unavailable = httpx2.MockTransport(lambda request: httpx2.Response(503, json={}))
    client = httpx2.Client(transport=unavailable, base_url="http://api")
    monkeypatch.setattr(api, "api_client", lambda: client)

    with pytest.raises(JobFailed) as excinfo:
        search.invoke({"query": "final reserve fuel"})

    assert excinfo.value.error_code == "api_error"
