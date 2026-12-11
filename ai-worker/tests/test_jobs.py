import pytest

from worker import jobs
from worker.jobs import JobFailed, report_final_failure, run_job


def test_ping_succeeds():
    run_job({"job_type": "ping", "job_id": "p-1", "payload": {}})


@pytest.mark.parametrize(
    "job",
    [
        {"job_type": "ping", "job_id": "p-2", "payload": {"fail": True}},
        {"job_type": "no_such_job", "job_id": "p-3"},
        {},
    ],
    ids=["ping-asked-to-fail", "unknown-job-type", "empty"],
)
def test_failing_jobs_raise(job):
    with pytest.raises(JobFailed):
        run_job(job)


def test_a_failed_assessment_marks_its_run_item_failed(monkeypatch):
    calls = []
    monkeypatch.setattr(jobs.api, "report_item_failure", lambda *args: calls.append(args))
    job = {"job_type": "assess_requirement", "job_id": "a-1", "payload": {"run_item_id": 7}}

    report_final_failure(job, JobFailed("bad output", "invalid_model_output", retryable=False))

    assert calls == [(7, "invalid_model_output")]


def test_a_failed_plan_leaves_an_empty_checklist(monkeypatch):
    calls = []
    monkeypatch.setattr(jobs.api, "put_plan", lambda *args: calls.append(args))
    job = {"job_type": "plan_run", "job_id": "p-9", "payload": {"run_id": 5}}

    report_final_failure(job, RuntimeError("boom"))

    assert calls == [(5, [], "internal_error")]
