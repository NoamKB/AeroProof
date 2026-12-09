"""Document upload (S3 + SQS order, duplicates, retry by re-upload) and listing."""

import hashlib
import json
from unittest.mock import patch

from botocore.exceptions import ClientError
from fastapi.testclient import TestClient

from app import documents
from app.main import app

PDF = b"%PDF-1.7 synthetic test manual"


def upload(api, content: bytes = PDF, filename: str = "om-a.pdf", **form):
    data = {"doc_type": "OM-A", **form}
    return api.post("/documents", files={"file": (filename, content)}, data=data)


def queued_jobs(aws) -> list[dict]:
    response = aws["sqs"].receive_message(QueueUrl=aws["queue_url"], MaxNumberOfMessages=10)
    return [json.loads(m["Body"]) for m in response.get("Messages", [])]


def test_upload_stores_file_queues_job_and_returns_202(api, aws):
    response = upload(api)

    assert response.status_code == 202
    body = response.json()
    assert body["status"] == "queued"
    assert body["title"] == "om-a.pdf"  # default title: the file name
    assert body["doc_type"] == "OM-A"
    assert "s3_key" not in body and "sha256" not in body

    key = f"documents/{hashlib.sha256(PDF).hexdigest()}.pdf"
    stored = aws["s3"].get_object(Bucket=aws["bucket"], Key=key)
    assert stored["Body"].read() == PDF

    [job] = queued_jobs(aws)
    assert job["job_type"] == "ingest_document"
    assert job["payload"] == {"document_id": body["id"]}


def test_same_file_twice_is_409_with_the_existing_id(api, aws):
    first = upload(api).json()

    response = upload(api, filename="renamed.pdf")

    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "duplicate_document"
    assert error["details"] == {"document_id": first["id"]}


def test_simultaneous_duplicate_is_caught_by_the_database(api):
    first = upload(api).json()
    real_lookup = documents.find_by_sha256
    # The race: the first lookup misses (the other upload has not committed yet), so the INSERT
    # runs, and the unique sha256 rejects it at flush(), before anything is sent to S3
    lookups = [lambda session, sha256: None, real_lookup]
    with patch.object(documents, "find_by_sha256", side_effect=lambda *a: lookups.pop(0)(*a)):
        response = upload(api)

    assert response.status_code == 409
    assert response.json()["error"]["details"] == {"document_id": first["id"]}


def test_queue_failure_marks_failed_and_reupload_retries_with_same_id(api, aws):
    with patch.object(documents, "send_job", side_effect=ClientError({}, "SendMessage")):
        response = upload(api)

    assert response.status_code == 503
    document_id = response.json()["error"]["details"]["document_id"]
    assert api.get(f"/documents/{document_id}").json()["error_code"] == "enqueue_failed"

    key = f"documents/{hashlib.sha256(PDF).hexdigest()}.pdf"
    aws["s3"].delete_object(Bucket=aws["bucket"], Key=key)  # even if the stored copy is gone

    retry = upload(api)  # same file, queue working again (R18)

    assert retry.status_code == 202
    assert retry.json()["id"] == document_id
    assert retry.json()["status"] == "queued"
    assert retry.json()["error_code"] is None
    assert [job["payload"] for job in queued_jobs(aws)] == [{"document_id": document_id}]
    assert aws["s3"].get_object(Bucket=aws["bucket"], Key=key)["Body"].read() == PDF


def test_storage_failure_leaves_no_document(api, aws):
    with patch.object(documents, "s3_client") as s3:
        s3.return_value.put_object.side_effect = ClientError({}, "PutObject")
        response = upload(api)

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "service_unavailable"
    assert api.get("/documents").json() == []
    assert queued_jobs(aws) == []


def test_file_checks(api, monkeypatch):
    assert upload(api, filename="manual.txt").status_code == 415
    assert upload(api, content=b"").status_code == 422
    assert upload(api, doc_type="  ").status_code == 422

    monkeypatch.setattr(documents, "MAX_UPLOAD_BYTES", 10)
    too_big = upload(api, content=b"x" * 11)
    assert too_big.status_code == 413
    assert too_big.json()["error"]["code"] == "file_too_large"


def test_missing_doc_type_is_a_validation_error(api):
    response = api.post("/documents", files={"file": ("om-a.pdf", PDF)})

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


def test_list_and_get_documents(api):
    created = upload(api, title="Operations Manual A").json()

    assert [d["id"] for d in api.get("/documents").json()] == [created["id"]]
    fetched = api.get(f"/documents/{created['id']}").json()
    assert fetched["title"] == "Operations Manual A"

    missing = api.get("/documents/999")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "document_not_found"


def test_documents_need_a_login():
    response = TestClient(app).get("/documents")  # no token, no override

    assert response.status_code == 401
