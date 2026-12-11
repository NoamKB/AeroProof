"""Finding detail, review with its audit log, the reviewer's section view, XLSX export (M7).
Postgres container + moto SQS. All text invented."""

import io

import pytest
from openpyxl import load_workbook
from tests.runs_support import approved, by_requirement, finding_body, get_run


@pytest.fixture
def finding(worker_api, library):
    """A covered finding on requirement 1 of an approved run; requirement 3 still queued."""
    run_id, items = approved(worker_api, library)
    item_id = items[library.ids[0]]["id"]
    saved = worker_api.post(
        f"/internal/run-items/{item_id}/finding", json=finding_body(library.chunk_id)
    )
    return run_id, saved.json()["id"]


def review(api, finding_id, **body):
    return api.post(f"/findings/{finding_id}/review", json=body)


def test_the_detail_links_each_verified_quote_to_its_section(worker_api, library, finding):
    run_id, finding_id = finding

    detail = worker_api.get(f"/findings/{finding_id}").json()

    assert detail["run_id"] == run_id and detail["requirement"]["ref"] == "EVAL-L1"
    assert (detail["ai_status"], detail["review_status"], detail["final_status"]) == (
        "covered",
        "pending",
        None,
    )
    [obligation] = detail["obligations"]
    assert obligation["proposed_label"] == "covered" and obligation["queries"] == [
        "contingency fuel"
    ]
    [quote] = obligation["quotes"]
    assert quote["citation"] == "OM-A 2.1.b" and quote["chunk_id"] == library.chunk_id
    assert detail["review_events"] == []

    section = worker_api.get(f"/chunks/{quote['chunk_id']}/section").json()
    assert section["section_path"] == "2.1" and section["chunks"][0]["text"].startswith(
        "b. Contingency"
    )


def test_accept_sets_the_final_status_and_logs_who_before_and_after(worker_api, finding):
    _, finding_id = finding

    detail = review(worker_api, finding_id, action="accept").json()

    assert (detail["review_status"], detail["final_status"]) == ("accepted", "covered")
    [event] = detail["review_events"]
    assert event["actor"] == "reviewer"
    assert event["before"] == {"review_status": "pending", "final_status": None, "note": None}
    assert event["after"] == {"review_status": "accepted", "final_status": "covered", "note": None}


def test_change_needs_another_status_and_a_note(worker_api, finding):
    _, finding_id = finding

    assert (
        review(worker_api, finding_id, action="change", final_status="partial").status_code == 422
    )
    assert review(worker_api, finding_id, action="change", note="Why").status_code == 422
    same = review(worker_api, finding_id, action="change", final_status="covered", note="Same")
    assert same.status_code == 422 and same.json()["error"]["code"] == "status_unchanged"

    detail = review(
        worker_api, finding_id, action="change", final_status="partial", note="Only 5%, no floor."
    ).json()

    assert (detail["review_status"], detail["final_status"]) == ("changed", "partial")
    assert detail["ai_status"] == "covered"  # the AI's finding is never modified
    assert detail["note"] == "Only 5%, no floor."


def test_reject_needs_a_note_and_leaves_no_final_status(worker_api, finding):
    _, finding_id = finding
    review(worker_api, finding_id, action="accept")

    assert review(worker_api, finding_id, action="reject").status_code == 422
    assert (
        review(
            worker_api, finding_id, action="reject", final_status="partial", note="x"
        ).status_code
        == 422
    )
    detail = review(worker_api, finding_id, action="reject", note="Quote out of context.").json()

    assert (detail["review_status"], detail["final_status"]) == ("rejected", None)
    assert detail["ai_status"] == "covered"
    accept, reject = detail["review_events"]  # every action logged, oldest first
    assert reject["before"]["review_status"] == "accepted"
    assert reject["after"] == {
        "review_status": "rejected",
        "final_status": None,
        "note": "Quote out of context.",
    }


def test_a_reviewed_finding_survives_a_late_delivery(worker_api, library, finding):
    run_id, finding_id = finding
    review(worker_api, finding_id, action="reject", note="Wrong.")
    item_id = by_requirement(get_run(worker_api, run_id))[library.ids[0]]["id"]

    late = worker_api.post(
        f"/internal/run-items/{item_id}/finding", json=finding_body(library.chunk_id)
    )

    assert late.json()["updated"] is False
    assert worker_api.get(f"/findings/{finding_id}").json()["review_status"] == "rejected"


def test_unknown_finding(worker_api, db_session):
    assert worker_api.get("/findings/999").status_code == 404
    assert review(worker_api, 999, action="accept").status_code == 404


def export_rows(api, run_id) -> dict[str, dict]:
    response = api.get(f"/runs/{run_id}/export")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/vnd.openxmlformats")
    sheet = load_workbook(io.BytesIO(response.content))["Matrix"]
    rows = list(sheet.iter_rows(values_only=True))
    header = rows[0]
    return {row[0]: dict(zip(header, row, strict=True)) for row in rows[1:]}


def test_the_export_never_shows_a_rejected_or_unreviewed_finding_as_a_conclusion(
    worker_api,
    library,
    finding,
):
    run_id, finding_id = finding

    pending = export_rows(worker_api, run_id)
    review(worker_api, finding_id, action="reject", note="Quote out of context.")
    rejected = export_rows(worker_api, run_id)
    review(worker_api, finding_id, action="accept")
    accepted = export_rows(worker_api, run_id)

    assert set(pending) == {"EVAL-L1", "EVAL-L3"}  # included items only; EVAL-L2 was excluded
    assert pending["EVAL-L1"]["Conclusion"] == "Not reviewed (AI proposal: Covered)"
    assert pending["EVAL-L1"]["Final status (reviewer)"] is None
    assert pending["EVAL-L3"]["Conclusion"] == "Not assessed yet"

    row = rejected["EVAL-L1"]
    assert row["Conclusion"] == "Rejected by reviewer: no conclusion"
    assert row["Final status (reviewer)"] is None
    assert row["AI status (proposal)"] == "Covered"  # visible for transparency only
    assert row["Reviewer note"] == "Quote out of context."
    assert row["Reviewed by"] == "reviewer"

    row = accepted["EVAL-L1"]
    assert (row["Conclusion"], row["Final status (reviewer)"]) == ("Covered", "Covered")
    assert row["Manual references"] == "OM-A 2.1.b"
    assert row["Obligations"] == "Covered: Contingency fuel of 5%"


def test_export_of_an_unknown_run(worker_api, db_session):
    assert worker_api.get("/runs/999/export").status_code == 404
