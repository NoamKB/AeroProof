"""The agent's API client functions against a fake compliance-api (httpx2.MockTransport)."""

import json

import httpx2
import pytest

from worker import api
from worker.errors import ApiRejected, JobFailed


@pytest.fixture
def fake_api(monkeypatch):
    """Answers with `replies[path]` (status, body) and records every request."""
    replies: dict[str, tuple[int, dict]] = {}
    requests: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        requests.append(request)
        status, body = replies[request.url.path]
        return httpx2.Response(status, json=body)

    client = httpx2.Client(transport=httpx2.MockTransport(handler), base_url="http://api")
    monkeypatch.setattr(api, "api_client", lambda: client)
    return replies, requests


def envelope(code):
    return {"error": {"code": code, "message": "m", "request_id": "r"}}


def test_search(fake_api):
    replies, requests = fake_api
    replies["/internal/search"] = (200, {"results": [{"chunk_id": 1}]})

    assert api.search("reserve fuel", top_k=5) == [{"chunk_id": 1}]
    assert requests[0].method == "POST"
    assert json.loads(requests[0].content) == {"query": "reserve fuel", "top_k": 5}


def test_read_section_of_an_unknown_chunk_is_rejected(fake_api):
    replies, _ = fake_api
    replies["/internal/chunks/99/section"] = (404, envelope("chunk_not_found"))

    with pytest.raises(ApiRejected) as excinfo:
        api.read_section(99)

    assert (excinfo.value.status_code, excinfo.value.code) == (404, "chunk_not_found")


@pytest.mark.parametrize("from_chunk, query", [(7, "ref=8.3.n&from=7"), (None, "ref=8.3.n")])
def test_resolve_reference(fake_api, from_chunk, query):
    replies, requests = fake_api
    replies["/internal/sections/resolve"] = (200, {"found": False, "reason": "x"})

    assert api.resolve_reference("8.3.n", from_chunk)["found"] is False
    assert requests[0].url.query.decode() == query


def test_post_finding(fake_api):
    replies, requests = fake_api
    replies["/internal/run-items/5/finding"] = (200, {"id": 1, "ai_status": "covered"})

    assert api.post_finding(5, {"rationale": "r"})["ai_status"] == "covered"
    assert json.loads(requests[0].content) == {"rationale": "r"}


@pytest.mark.parametrize("status", [401, 500, 503])
def test_server_and_auth_errors_are_not_rejections(fake_api, status):
    # Only a refused request is ApiRejected; these fail the job as before (and it is retried)
    replies, _ = fake_api
    replies["/internal/search"] = (status, envelope("x"))

    with pytest.raises(JobFailed) as excinfo:
        api.search("q")

    assert not isinstance(excinfo.value, ApiRejected)
    assert excinfo.value.error_code == "api_error"
