"""POST /runs (minimal M5 path): run + items, one assess_requirement job per item.
Postgres container + moto SQS. All text invented."""

import json

import pytest
from botocore.exceptions import ClientError
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import runs
from app.main import app
from app.models import Document, Requirement, Run, RunItem


@pytest.fixture
def requirement_ids(db_session):
    rows = [
        Requirement(ref=f"EVAL-T{i}", topic="Fuel", text=f"Requirement {i}.", language="en")
        for i in (1, 2)
    ]
    db_session.add_all(rows)
    db_session.commit()
    return [r.id for r in rows]


@pytest.fixture
def ready_document(db_session):
    document = Document(title="OM-A", doc_type="OM-A", s3_key="k", sha256="0" * 64, status="ready")
    db_session.add(document)
    db_session.commit()
    return document


def received_jobs(aws) -> list[dict]:
    response = aws["sqs"].receive_message(QueueUrl=aws["queue_url"], MaxNumberOfMessages=10)
    return [json.loads(m["Body"]) for m in response.get("Messages", [])]


def test_creates_run_items_and_one_job_each(api, aws, db_session, requirement_ids, ready_document):
    first, second = requirement_ids

    response = api.post(
        "/runs", json={"request_text": "Fuel check", "requirement_ids": [first, second, first]}
    )

    assert response.status_code == 202
    run = response.json()
    assert run["status"] == "running"
    assert [i["requirement_id"] for i in run["items"]] == [first, second]  # repeat dropped
    assert {i["job_status"] for i in run["items"]} == {"queued"}
    assert db_session.get(Run, run["id"]).created_by == "reviewer"

    jobs = sorted(received_jobs(aws), key=lambda j: j["payload"]["run_item_id"])
    assert [j["job_type"] for j in jobs] == ["assess_requirement"] * 2
    payload = jobs[0]["payload"]
    assert payload["run_id"] == run["id"]
    assert payload["run_item_id"] == run["items"][0]["id"]
    assert payload["requirement"] == {
        "id": first,
        "ref": "EVAL-T1",
        "topic": "Fuel",
        "text": "Requirement 1.",
        "language": "en",
    }


def test_unknown_requirement_creates_nothing(api, aws, db_session, requirement_ids):
    response = api.post("/runs", json={"request_text": "x", "requirement_ids": [999, 998]})

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "unknown_requirements"
    assert error["details"] == {"requirement_ids": [999, 998]}
    assert db_session.scalars(select(Run)).all() == []
    assert received_jobs(aws) == []


@pytest.mark.parametrize(
    "body",
    [{"request_text": "x", "requirement_ids": []}, {"request_text": "", "requirement_ids": [1]}],
)
def test_invalid_body(api, body):
    assert api.post("/runs", json=body).status_code == 422


def test_queue_failure_leaves_items_pending(
    api, db_session, requirement_ids, ready_document, monkeypatch
):
    def broken_send(job_type, payload):
        raise ClientError({"Error": {"Code": "InternalError"}}, "SendMessage")

    monkeypatch.setattr(runs, "send_job", broken_send)

    response = api.post("/runs", json={"request_text": "x", "requirement_ids": requirement_ids})

    assert response.status_code == 503
    details = response.json()["error"]["details"]
    db_session.expire_all()
    items = db_session.scalars(select(RunItem)).all()
    assert sorted(details["run_item_ids"]) == sorted(i.id for i in items)
    assert {i.job_status for i in items} == {"pending"}


@pytest.mark.parametrize("status", [None, "queued", "processing", "failed"])
def test_no_ready_document_creates_nothing(api, aws, db_session, requirement_ids, status):
    if status:  # a manual exists but is not searchable
        db_session.add(
            Document(title="t", doc_type="OM-A", s3_key="k", sha256="1" * 64, status=status)
        )
        db_session.commit()

    response = api.post("/runs", json={"request_text": "x", "requirement_ids": requirement_ids})

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "no_ready_documents"
    assert db_session.scalars(select(Run)).all() == []
    assert db_session.scalars(select(RunItem)).all() == []
    assert received_jobs(aws) == []


def test_needs_the_reviewer_token(db_session):
    response = TestClient(app).post("/runs", json={"request_text": "x", "requirement_ids": [1]})

    assert response.status_code == 401
