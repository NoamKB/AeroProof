"""What a job does, once its message has been received and parsed.

Job message body (JSON): {"job_type": "...", "job_id": "<id>", "payload": {...}}
- ping: tests the pipeline (CD smoke test).
- ingest_document: M2 fetches the file and reports the status; M3 adds parsing and chunking.
Later milestones add plan_run and assess_requirement.

Delivery is at-least-once: every job must be safe to run twice.
"""

import logging

from worker import api
from worker.errors import JobFailed

logger = logging.getLogger(__name__)


def run_job(job: dict) -> None:
    """Run one job. Returns on success; raises on failure (the consumer retries)."""
    job_type = job.get("job_type")
    job_id = job.get("job_id")

    if job_type == "ping":
        if job.get("payload", {}).get("fail"):
            # A job that always fails: proves retries and the DLQ work (M1 done-when)
            raise JobFailed(f"ping job {job_id} asked to fail")
        logger.info("ping job processed job_id=%s", job_id)
        return
    if job_type == "ingest_document":
        ingest_document(job["payload"]["document_id"])
        return

    raise JobFailed(f"unknown job_type {job_type!r} (job_id={job_id})")


def ingest_document(document_id: int) -> None:
    # The API answers with the status it has stored. Anything but "processing" means another
    # delivery of this job already finished it (ready / failed): nothing left to do.
    status = api.report_document_status(document_id, "processing")
    if status != "processing":
        logger.info(
            "document_id=%s is already %s; duplicate delivery, skipped", document_id, status
        )
        return

    content = api.download(api.get_download_url(document_id))
    logger.info("document_id=%s downloaded bytes=%s", document_id, len(content))
    # M3: parse and chunk `content`, send the chunks to the API, then report ready

    api.report_document_status(document_id, "ready")


def report_final_failure(job: dict, exc: Exception) -> None:
    """The last attempt failed: tell the API, so the document does not stay "processing".

    Never raises: the message must still be released to reach the DLQ.
    """
    if job.get("job_type") != "ingest_document":
        return  # ping has nothing to report
    error_code = exc.error_code if isinstance(exc, JobFailed) else "internal_error"
    try:
        document_id = job["payload"]["document_id"]
        api.report_document_status(document_id, "failed", error_code)
        logger.info("document_id=%s reported failed error_code=%s", document_id, error_code)
    except Exception:
        logger.exception("could not report the failure of job_id=%s", job.get("job_id"))
