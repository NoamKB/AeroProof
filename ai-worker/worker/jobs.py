"""What a job does, once its message has been received and parsed.

Job message body (JSON): {"job_type": "ping", "job_id": "<id>", "payload": {...}}
M1 has one job type, `ping`, used to test the pipeline. M2+ adds ingest_document, plan_run,
assess_requirement.
"""

import logging

logger = logging.getLogger(__name__)


class JobFailed(Exception):
    """The job could not be done. The message must stay in the queue (retry, then the DLQ)."""


def run_job(job: dict) -> None:
    """Run one job. Returns on success; raises JobFailed on failure."""
    job_type = job.get("job_type")
    job_id = job.get("job_id")

    if job_type == "ping":
        if job.get("payload", {}).get("fail"):
            # A job that always fails: proves retries and the DLQ work (M1 done-when)
            raise JobFailed(f"ping job {job_id} asked to fail")
        logger.info("ping job processed job_id=%s", job_id)
        return

    raise JobFailed(f"unknown job_type {job_type!r} (job_id={job_id})")
