"""ingest_document against a fake compliance-api + S3 (httpx2.MockTransport, no network)."""

import json

import httpx2
import pytest

from worker import api
from worker.errors import JobFailed
from worker.jobs import report_final_failure, run_job

TOKEN = "test-service-token"
FILE = b"%PDF-1.7 synthetic test manual"
PRESIGNED = "https://bucket.s3.test/documents/abc.pdf?X-Amz-Signature=sig"


class FakeApi:
    """Answers like compliance-api (#7, #8) and S3; records every request."""

    def __init__(self, status="queued", download_status=200, api_down=False):
        self.status = status
        self.download_status = download_status
        self.api_down = api_down
        self.requests = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        if request.url.host == "bucket.s3.test":
            return httpx2.Response(self.download_status, content=FILE)
        if self.api_down:
            raise httpx2.ConnectError("connection refused")
        if request.url.path == "/internal/documents/7/download-url":
            return httpx2.Response(200, json={"url": PRESIGNED, "expires_in": 900})
        if request.url.path == "/internal/documents/7/status":
            new = json.loads(request.content)
            if self.status not in ("ready", "failed"):  # final statuses never change
                self.status = new["status"]
            return httpx2.Response(200, json={"id": 7, "status": self.status})
        return httpx2.Response(404, json={"error": {"code": "not_found"}})

    def reported(self):
        return [
            json.loads(r.content)["status"] for r in self.requests if r.url.path.endswith("/status")
        ]


@pytest.fixture
def fake_api(monkeypatch):
    fake = FakeApi()
    transport = httpx2.MockTransport(fake)
    headers = {"Authorization": f"Bearer {TOKEN}"}
    api_client = httpx2.Client(transport=transport, base_url="http://api", headers=headers)
    monkeypatch.setattr(api, "api_client", lambda: api_client)
    download_client = httpx2.Client(transport=transport)
    monkeypatch.setattr(api, "download_client", lambda: download_client)
    return fake


def ingest_job():
    return {"job_type": "ingest_document", "job_id": "j-1", "payload": {"document_id": 7}}


def test_ingest_reports_processing_downloads_then_ready(fake_api):
    run_job(ingest_job())

    assert fake_api.reported() == ["processing", "ready"]
    assert fake_api.status == "ready"
    api_calls = [r for r in fake_api.requests if r.url.host == "api"]
    assert all(r.headers["authorization"] == f"Bearer {TOKEN}" for r in api_calls)
    [s3_call] = [r for r in fake_api.requests if r.url.host == "bucket.s3.test"]
    assert "authorization" not in s3_call.headers  # S3 rejects a presigned URL + auth header


def test_duplicate_delivery_of_a_finished_job_stops_quietly(fake_api):
    fake_api.status = "ready"  # another copy of this job already finished

    run_job(ingest_job())  # no error: the message is deleted

    assert fake_api.reported() == ["processing"]  # asked once, got "ready", stopped
    assert not any(r.url.host == "bucket.s3.test" for r in fake_api.requests)


def test_download_failure_raises_with_its_error_code(fake_api):
    fake_api.download_status = 403  # e.g. the URL expired

    with pytest.raises(JobFailed) as excinfo:
        run_job(ingest_job())

    assert excinfo.value.error_code == "download_failed"
    # The URL grants access: never in the error, nor in the chained cause a traceback would log
    assert PRESIGNED not in str(excinfo.value)
    assert excinfo.value.__cause__ is None and excinfo.value.__suppress_context__
    assert fake_api.status == "processing"  # failed is reported only on the last attempt


def test_api_down_raises_api_unreachable(fake_api):
    fake_api.api_down = True

    with pytest.raises(JobFailed) as excinfo:
        run_job(ingest_job())

    assert excinfo.value.error_code == "api_unreachable"


def test_final_failure_is_reported_with_the_error_code(fake_api):
    fake_api.status = "processing"

    report_final_failure(ingest_job(), JobFailed("download failed (403)", "download_failed"))

    assert fake_api.status == "failed"
    status_call = [r for r in fake_api.requests if r.url.path.endswith("/status")][-1]
    assert json.loads(status_call.content)["error_code"] == "download_failed"


def test_final_failure_report_never_raises(fake_api):
    fake_api.api_down = True

    report_final_failure(ingest_job(), RuntimeError("boom"))  # logged, not raised


def test_ping_has_nothing_to_report(fake_api):
    report_final_failure({"job_type": "ping", "job_id": "p-1"}, JobFailed("x"))

    assert fake_api.requests == []
