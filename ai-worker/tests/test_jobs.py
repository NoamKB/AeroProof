import pytest

from worker.jobs import JobFailed, run_job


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
