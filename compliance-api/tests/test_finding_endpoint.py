"""POST /internal/run-items/{id}/finding: verification on save, upsert, reviewed findings kept.
Postgres container; rows inserted directly. All text invented."""

import pytest
from sqlalchemy import func, select

from app.models import Chunk, Document, Evidence, Finding, Requirement, Run, RunItem

CHUNK_TEXT = "The commander shall ensure that the final reserve fuel is not less than 30 minutes."


@pytest.fixture
def item(db_session):
    """A run item and one chunk. Returns (run_item_id, chunk_id)."""
    requirement = Requirement(ref="EVAL-T1", topic="Fuel", text="Plan reserve fuel.", language="en")
    document = Document(title="OM-A", doc_type="OM-A", s3_key="k", sha256="0" * 64, status="ready")
    db_session.add_all([requirement, document])
    db_session.flush()
    run = Run(request_text="fuel", status="running", created_by="reviewer")
    chunk = Chunk(
        document_id=document.id, seq=0, section_path="8.3.a", paths=["8.3.a"],
        context="OM-A > 8", page=None, text=CHUNK_TEXT,
    )  # fmt: skip
    db_session.add_all([run, chunk])
    db_session.flush()
    run_item = RunItem(run_id=run.id, requirement_id=requirement.id)
    db_session.add(run_item)
    db_session.commit()
    return run_item.id, chunk.id


def body(chunk_id, quotes=("not less than 30 minutes",), label="covered"):
    return {
        "obligations": [
            {
                "text": "Final reserve fuel of at least 30 minutes",
                "label": label,
                "quotes": [{"chunk_id": chunk_id, "quote": q} for q in quotes],
                "queries": ["final reserve fuel"],
            },
            {"text": "Record the reserve in the flight plan", "label": "not_found"},
        ],
        "rationale": "Reserve stated; recording not found.",
        "suggested_fix": "Add the recording duty.",
        "model": "claude-opus-5-5",
        "prompt_version": "assess_v1",
        "trace_id": "trace-1",
    }


def post(api, run_item_id, payload):
    return api.post(f"/internal/run-items/{run_item_id}/finding", json=payload)


def count(db_session, model):
    db_session.expire_all()
    return db_session.scalar(select(func.count()).select_from(model))


def test_saves_verified_finding_with_derived_status(worker_api, db_session, item):
    run_item_id, chunk_id = item

    response = post(worker_api, run_item_id, body(chunk_id))

    assert response.status_code == 200
    finding = response.json()
    assert finding["ai_status"] == "partial"  # covered + not_found (A9)
    assert finding["updated"] is True and finding["dropped_quotes"] == []
    assert finding["obligations"][0]["proposed_label"] == "covered"
    assert finding["review_status"] == "pending"
    evidence = db_session.scalars(select(Evidence)).all()
    assert [(e.chunk_id, e.obligation_idx, e.quote) for e in evidence] == [
        (chunk_id, 0, "not less than 30 minutes")
    ]


def test_unverifiable_quote_is_dropped_and_reported(worker_api, db_session, item):
    run_item_id, chunk_id = item

    response = post(worker_api, run_item_id, body(chunk_id, quotes=["not less than 45 minutes"]))

    finding = response.json()
    assert finding["ai_status"] == "no_evidence_found"  # its only quote failed → not_found
    stored = finding["obligations"][0]
    assert (stored["proposed_label"], stored["label"], stored["quotes"]) == (
        "covered",
        "not_found",
        [],
    )
    assert [d["reason"] for d in finding["dropped_quotes"]] == ["not_in_chunk"]
    assert stored["dropped_quotes"][0]["quote"] == "not less than 45 minutes"
    assert count(db_session, Evidence) == 0


def test_quote_from_a_chunk_of_a_non_ready_document_is_dropped(worker_api, db_session, item):
    # The chunk exists and the quote is in its text, but its document is not ready (e.g. a
    # re-ingestion still processing): it is not evidence
    run_item_id, chunk_id = item
    document_id = db_session.get(Chunk, chunk_id).document_id
    db_session.get(Document, document_id).status = "processing"
    db_session.commit()

    finding = post(worker_api, run_item_id, body(chunk_id)).json()

    assert [d["reason"] for d in finding["dropped_quotes"]] == ["chunk_not_found"]
    assert finding["obligations"][0]["label"] == "not_found"
    assert finding["ai_status"] == "no_evidence_found"
    assert count(db_session, Evidence) == 0


def test_redelivery_replaces_the_finding_and_its_evidence(worker_api, db_session, item):
    run_item_id, chunk_id = item
    first = post(worker_api, run_item_id, body(chunk_id)).json()

    second = post(worker_api, run_item_id, body(chunk_id, quotes=["final reserve fuel"])).json()

    assert second["id"] == first["id"]  # same finding, updated in place
    assert count(db_session, Finding) == 1
    assert [e.quote for e in db_session.scalars(select(Evidence))] == ["final reserve fuel"]


def test_reviewed_finding_is_kept(worker_api, db_session, item):
    run_item_id, chunk_id = item
    finding_id = post(worker_api, run_item_id, body(chunk_id)).json()["id"]
    finding = db_session.get(Finding, finding_id)
    finding.review_status = "accepted"
    db_session.commit()

    response = post(worker_api, run_item_id, body(chunk_id, label="contradicted"))

    assert response.status_code == 200
    assert response.json()["updated"] is False
    assert response.json()["ai_status"] == "partial"  # unchanged


def test_unknown_run_item(worker_api, item):
    response = post(worker_api, 999, body(item[1]))

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "run_item_not_found"


@pytest.mark.parametrize(
    "change",
    [
        {"obligations": []},  # at least one obligation
        {"model": ""},
        {"obligations": [{"text": "x", "label": "maybe"}]},  # not a label
    ],
)
def test_invalid_body(worker_api, item, change):
    response = post(worker_api, item[0], {**body(item[1]), **change})

    assert response.status_code == 422


def test_needs_the_service_token(api, item):
    # `api` is the reviewer client: /internal/* refuses it
    response = post(api, item[0], body(item[1]))

    assert response.status_code == 401
