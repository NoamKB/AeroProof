"""Run lifecycle (M7): planning → plan_ready → running → completed, item jobs, retries, late and
duplicate deliveries. Postgres container + moto SQS. All text invented."""

import pytest
from botocore.exceptions import ClientError
from sqlalchemy import select
from tests.runs_support import approved, by_requirement, finding_body, get_run, jobs, plan

from app import runs
from app.config import get_settings
from app.models import Document, Run, RunItem

# --- Planning ---------------------------------------------------------------------------------


def test_a_request_starts_planning_with_the_whole_library(worker_api, aws, library):
    response = worker_api.post("/runs", json={"request_text": "  Check the fuel policy "})

    assert response.status_code == 202
    run = response.json()
    assert run["status"] == "planning" and run["items"] == []
    [job] = jobs(aws)
    assert job["job_type"] == "plan_run"
    assert job["payload"]["run_id"] == run["id"]
    assert job["payload"]["request_text"] == "Check the fuel policy"
    assert [r["id"] for r in job["payload"]["library"]] == library.ids
    assert job["payload"]["library"][0] == {
        "id": library.ids[0], "ref": "EVAL-L1", "topic": "Fuel", "text": "Requirement 1.",
        "language": "en",
    }  # fmt: skip


def test_planning_needs_a_library(api, aws, db_session):
    db_session.add(
        Document(title="t", doc_type="OM-A", s3_key="k", sha256="1" * 64, status="ready")
    )
    db_session.commit()

    response = api.post("/runs", json={"request_text": "x"})

    assert response.status_code == 409 and response.json()["error"]["code"] == "no_requirements"
    assert jobs(aws) == []


def test_a_library_too_large_for_one_message_falls_back_to_choosing_by_hand(
    api, aws, db_session, library, monkeypatch
):
    monkeypatch.setattr(get_settings(), "sqs_max_message_bytes", 200)

    response = api.post("/runs", json={"request_text": "x"})

    assert response.status_code == 202
    run = response.json()
    assert (run["status"], run["error_code"]) == ("plan_ready", "library_too_large")
    assert jobs(aws) == []


def test_a_plan_job_sqs_refuses_leaves_a_checklist_to_fill_by_hand(api, library, monkeypatch):
    def broken_send(job_type, payload):
        raise ClientError({"Error": {"Code": "InternalError"}}, "SendMessage")

    monkeypatch.setattr(runs, "send_job", broken_send)

    response = api.post("/runs", json={"request_text": "x"})

    assert response.status_code == 503
    run_id = response.json()["error"]["details"]["run_id"]
    run = get_run(api, run_id)
    assert (run["status"], run["error_code"]) == ("plan_ready", "enqueue_failed")


def test_the_plan_becomes_the_checklist_and_ids_outside_the_library_are_dropped(
    worker_api, library
):
    first, second, _ = library.ids
    run_id = worker_api.post("/runs", json={"request_text": "x"}).json()["id"]
    items = [
        {"requirement_id": first, "include": True, "reason": "Fuel planning."},
        {"requirement_id": 999, "include": True, "reason": "Invented."},
        {"requirement_id": second, "include": False, "reason": "Nearest excluded."},
        {"requirement_id": first, "include": False, "reason": "Repeated."},
    ]

    result = worker_api.put(f"/internal/runs/{run_id}/plan", json={"items": items}).json()

    assert result["stored"] is True and result["dropped_requirement_ids"] == [999, first]
    run = get_run(worker_api, run_id)
    assert run["status"] == "plan_ready" and run["error_code"] is None
    items = by_requirement(run)
    assert (items[first]["included"], items[first]["planner_reason"]) == (True, "Fuel planning.")
    assert (items[second]["included"], items[second]["job_status"]) == (False, "pending")
    assert run["counts"]["included"] == 1


def test_a_failed_plan_leaves_an_empty_checklist(worker_api, library):
    run_id = worker_api.post("/runs", json={"request_text": "x"}).json()["id"]

    body = {"items": [], "error_code": "invalid_model_output"}
    worker_api.put(f"/internal/runs/{run_id}/plan", json=body)

    run = get_run(worker_api, run_id)
    assert (run["status"], run["error_code"], run["items"]) == (
        "plan_ready",
        "invalid_model_output",
        [],
    )


def test_a_late_or_duplicate_plan_never_replaces_the_checklist(worker_api, library):
    first, second, third = library.ids
    run_id = plan(worker_api, library, [(0, True)])
    late = {"items": [{"requirement_id": third, "include": True, "reason": "late"}]}

    duplicate = worker_api.put(f"/internal/runs/{run_id}/plan", json=late).json()
    worker_api.post(f"/runs/{run_id}/approve", json={"requirement_ids": [first, second]})
    after_approval = worker_api.put(f"/internal/runs/{run_id}/plan", json=late).json()

    assert duplicate["stored"] is False and after_approval["stored"] is False
    run = get_run(worker_api, run_id)
    assert run["status"] == "running"
    assert set(by_requirement(run)) == {first, second}  # the approved checklist, untouched


# --- Approval ---------------------------------------------------------------------------------


def test_approval_queues_the_final_checklist_only(worker_api, aws, library):
    first, second, third = library.ids
    run_id = plan(worker_api, library, [(0, True), (1, False)])

    response = worker_api.post(f"/runs/{run_id}/approve", json={"requirement_ids": [first, third]})

    assert response.status_code == 200
    run = response.json()
    assert run["status"] == "running"
    items = by_requirement(run)
    assert (items[first]["included"], items[first]["job_status"]) == (True, "queued")
    assert (items[second]["included"], items[second]["job_status"]) == (False, "pending")
    assert (items[third]["included"], items[third]["planner_reason"]) == (True, None)  # by hand
    sent = jobs(aws)
    assert {
        j["payload"]["requirement"]["id"] for j in sent if j["job_type"] == "assess_requirement"
    } == {
        first,
        third,
    }


@pytest.mark.parametrize("when", ["planning", "running"])
def test_only_a_ready_plan_is_approved(worker_api, library, when):
    if when == "planning":
        run_id = worker_api.post("/runs", json={"request_text": "x"}).json()["id"]
    else:
        run_id = plan(worker_api, library, [(0, True)])
        worker_api.post(f"/runs/{run_id}/approve", json={"requirement_ids": [library.ids[0]]})

    response = worker_api.post(f"/runs/{run_id}/approve", json={"requirement_ids": library.ids})

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "invalid_run_state"


def test_approving_an_unknown_requirement_changes_nothing(worker_api, library):
    run_id = plan(worker_api, library, [(0, True)])

    response = worker_api.post(f"/runs/{run_id}/approve", json={"requirement_ids": [999]})

    assert response.status_code == 422
    assert get_run(worker_api, run_id)["status"] == "plan_ready"


def test_unknown_run(worker_api, library):
    assert worker_api.get("/runs/999").status_code == 404
    assert worker_api.post("/runs/999/approve", json={"requirement_ids": [1]}).status_code == 404
    assert worker_api.post("/runs/999/items/1/retry").status_code == 404
    assert worker_api.put("/internal/runs/999/plan", json={"items": []}).status_code == 404


# --- Progress and completion ------------------------------------------------------------------


def test_the_run_completes_when_every_included_item_is_done_or_failed(worker_api, library):
    first, second, third = library.ids
    run_id, items = approved(worker_api, library)

    worker_api.post(
        f"/internal/run-items/{items[first]['id']}/finding", json=finding_body(library.chunk_id)
    )
    assert get_run(worker_api, run_id)["status"] == "running"
    failure = {"error_code": "invalid_model_output"}
    state = worker_api.post(
        f"/internal/run-items/{items[third]['id']}/failure", json=failure
    ).json()

    assert state == {
        "run_item_id": items[third]["id"],
        "job_status": "failed",
        "run_status": "completed",
    }
    run = get_run(worker_api, run_id)
    assert run["counts"] == {"included": 2, "pending": 0, "queued": 0, "done": 1, "failed": 1}
    rows = by_requirement(run)
    assert rows[second]["job_status"] == "pending"  # excluded: never counts
    assert rows[first]["finding"]["ai_status"] == "covered"
    assert rows[first]["finding"]["references"] == ["OM-A 2.1.b"]
    assert rows[third]["error_code"] == "invalid_model_output"
    [summary] = worker_api.get("/runs").json()
    assert summary["status"] == "completed" and summary["counts"]["done"] == 1


def test_a_late_failure_report_never_overwrites_a_done_item(worker_api, library):
    first = library.ids[0]
    run_id, items = approved(worker_api, library)
    item_id = items[first]["id"]
    worker_api.post(f"/internal/run-items/{item_id}/finding", json=finding_body(library.chunk_id))

    state = worker_api.post(f"/internal/run-items/{item_id}/failure", json={"error_code": "x"})

    assert state.json()["job_status"] == "done"
    assert by_requirement(get_run(worker_api, run_id))[first]["error_code"] is None


def test_a_failed_item_is_retried_and_completes_the_run_again(worker_api, aws, library):
    first, _, third = library.ids
    run_id, items = approved(worker_api, library)
    worker_api.post(
        f"/internal/run-items/{items[first]['id']}/finding", json=finding_body(library.chunk_id)
    )
    worker_api.post(f"/internal/run-items/{items[third]['id']}/failure", json={"error_code": "x"})
    jobs(aws)  # drain

    response = worker_api.post(f"/runs/{run_id}/items/{items[third]['id']}/retry")

    assert response.status_code == 200
    run = response.json()
    item = by_requirement(run)[third]
    assert run["status"] == "running"
    assert (item["job_status"], item["error_code"], item["attempts"]) == ("queued", None, 1)
    [job] = jobs(aws)
    assert job["payload"]["run_item_id"] == item["id"]
    again = worker_api.post(f"/runs/{run_id}/items/{item['id']}/retry")
    assert again.status_code == 409 and again.json()["error"]["code"] == "invalid_item_state"

    worker_api.post(
        f"/internal/run-items/{item['id']}/finding", json=finding_body(library.chunk_id)
    )
    assert get_run(worker_api, run_id)["status"] == "completed"


@pytest.mark.parametrize("which", ["done", "excluded"])
def test_only_a_failed_included_item_is_retried(worker_api, library, which):
    first, second, _ = library.ids
    run_id, items = approved(worker_api, library)
    if which == "done":
        item_id = items[first]["id"]
        worker_api.post(
            f"/internal/run-items/{item_id}/finding", json=finding_body(library.chunk_id)
        )
    else:
        item_id = items[second]["id"]

    response = worker_api.post(f"/runs/{run_id}/items/{item_id}/retry")

    assert response.status_code == 409 and response.json()["error"]["code"] == "invalid_item_state"


def test_a_finding_after_a_failure_report_counts(worker_api, library):
    first = library.ids[0]
    run_id, items = approved(worker_api, library)
    item_id = items[first]["id"]
    worker_api.post(f"/internal/run-items/{item_id}/failure", json={"error_code": "x"})

    worker_api.post(f"/internal/run-items/{item_id}/finding", json=finding_body(library.chunk_id))

    item = by_requirement(get_run(worker_api, run_id))[first]
    assert (item["job_status"], item["error_code"]) == ("done", None)


def test_jobs_sqs_refuses_stay_retryable(worker_api, aws, db_session, library, monkeypatch):
    first, _, third = library.ids
    run_id = plan(worker_api, library, [(0, True), (2, True)])

    def broken_send(job_type, payload):
        raise ClientError({"Error": {"Code": "InternalError"}}, "SendMessage")

    with monkeypatch.context() as m:
        m.setattr(runs, "send_job", broken_send)
        response = worker_api.post(
            f"/runs/{run_id}/approve", json={"requirement_ids": [first, third]}
        )

    assert response.status_code == 503
    details = response.json()["error"]["details"]
    run = get_run(worker_api, run_id)
    assert run["status"] == "running"  # not completed: nothing ran
    assert {(i["job_status"], i["error_code"]) for i in run["items"]} == {
        ("pending", "enqueue_failed")
    }
    assert sorted(details["run_item_ids"]) == sorted(i["id"] for i in run["items"])

    item_id = by_requirement(run)[first]["id"]
    retried = worker_api.post(f"/runs/{run_id}/items/{item_id}/retry").json()
    assert by_requirement(retried)[first]["job_status"] == "queued"
    sent = [j for j in jobs(aws) if j["job_type"] == "assess_requirement"]
    assert [j["payload"]["run_item_id"] for j in sent] == [item_id]


def test_the_direct_path_is_unchanged(worker_api, aws, db_session, library):
    """POST /runs with requirement_ids: running at once (the eval harness's path)."""
    response = worker_api.post(
        "/runs", json={"request_text": "x", "requirement_ids": library.ids[:2]}
    )

    run = response.json()
    assert run["status"] == "running" and run["counts"]["queued"] == 2
    assert {j["job_type"] for j in jobs(aws)} == {"assess_requirement"}
    db_session.expire_all()
    assert db_session.scalar(select(Run)).status == "running"
    assert len(db_session.scalars(select(RunItem)).all()) == 2
