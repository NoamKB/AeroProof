"""Worker endpoints: presigned download URL and document status rules (api.md #7-#8, R17)."""

import pytest
import requests
from fastapi.testclient import TestClient

from app.auth import require_service
from app.main import app

PDF = b"%PDF-1.7 synthetic test manual"


@pytest.fixture
def worker(api):
    """The same client, also accepted on /internal/* (the token itself is tested in test_auth)."""
    app.dependency_overrides[require_service] = lambda: None
    return api


@pytest.fixture
def document_id(api) -> int:
    response = api.post("/documents", files={"file": ("om-a.pdf", PDF)}, data={"doc_type": "OM-A"})
    return response.json()["id"]


def set_status(worker, document_id, status, error_code=None):
    body = {"status": status, "error_code": error_code}
    return worker.put(f"/internal/documents/{document_id}/status", json=body)


def test_download_url_serves_the_uploaded_file(worker, document_id):
    response = worker.get(f"/internal/documents/{document_id}/download-url")

    assert response.status_code == 200
    body = response.json()
    assert body["expires_in"] == 900
    assert "X-Amz-Signature=" in body["url"]
    # moto answers presigned URLs too: the URL alone (no AWS credentials) returns the file
    assert requests.get(body["url"], timeout=5).content == PDF


def test_download_url_for_unknown_document_is_404(worker):
    response = worker.get("/internal/documents/999/download-url")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "document_not_found"


def test_normal_path_queued_processing_ready(worker, document_id):
    assert set_status(worker, document_id, "processing").json()["status"] == "processing"
    assert set_status(worker, document_id, "ready").json()["status"] == "ready"


def test_failure_stores_the_error_code(worker, document_id):
    set_status(worker, document_id, "processing")

    body = set_status(worker, document_id, "failed", "download_failed").json()

    assert (body["status"], body["error_code"]) == ("failed", "download_failed")


def test_repeated_report_is_harmless(worker, document_id):
    set_status(worker, document_id, "processing")

    response = set_status(worker, document_id, "processing")

    assert response.status_code == 200
    assert response.json()["status"] == "processing"


@pytest.mark.parametrize("final", ["ready", "failed"])
@pytest.mark.parametrize("late", ["processing", "ready", "failed"])
def test_final_status_is_never_overwritten(worker, document_id, final, late):
    set_status(worker, document_id, "processing")
    set_status(worker, document_id, final, "x" if final == "failed" else None)

    response = set_status(worker, document_id, late, "late" if late == "failed" else None)

    # 200 with the stored status: the worker sees another delivery already finished
    assert response.status_code == 200
    assert response.json()["status"] == final


def test_impossible_step_is_409(worker, document_id):
    response = set_status(worker, document_id, "ready")  # skipping processing: a bug

    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "invalid_status_transition"
    assert error["details"] == {"status": "queued"}


@pytest.mark.parametrize(
    "body",
    [{"status": "failed"}, {"status": "queued"}, {"status": "done"}],
    ids=["failed-without-error-code", "queued-is-api-only", "unknown"],
)
def test_invalid_status_body_is_422(worker, document_id, body):
    response = worker.put(f"/internal/documents/{document_id}/status", json=body)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


def test_internal_routes_need_the_service_token(api, document_id):
    # `api` is logged in as the reviewer only: the reviewer may not call /internal/*
    response = TestClient(app).get(f"/internal/documents/{document_id}/download-url")

    assert response.status_code == 401
