"""What a job does, once its message has been received and parsed.

Job message body (JSON): {"job_type": "...", "job_id": "<id>", "payload": {...}}
- ping: tests the pipeline (CD smoke test).
- ingest_document: fetch the file, parse and chunk it, send the chunks to the API (which embeds
  and stores them), report the status (M2 + M3).
- assess_requirement: run the assessment agent on one requirement, post its finding; the API
  verifies the quotes, derives the status and stores it (M5).
M7 adds plan_run.

Delivery is at-least-once: every job must be safe to run twice.
"""

import logging

from worker import api
from worker.agent.baseline import build_baseline_graph
from worker.agent.graph import build_graph
from worker.agent.model import chat_model
from worker.agent.prompts import is_baseline
from worker.agent.tracing import flush_traces, tracing_handler
from worker.config import get_settings
from worker.errors import JobFailed
from worker.ingest import Block
from worker.ingest.chunker import chunk_blocks
from worker.ingest.docx_parser import parse_docx
from worker.ingest.pdf_parser import parse_pdf
from worker.planning import plan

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
    if job_type == "assess_requirement":
        assess_requirement(job["payload"])
        return
    if job_type == "plan_run":
        plan_run(job["payload"])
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

    blocks = parse(content)
    chunks = chunk_blocks(blocks)
    if not chunks:  # e.g. only headings after the front matter
        raise JobFailed("no text to index", "no_extractable_text")
    logger.info("document_id=%s blocks=%s chunks=%s", document_id, len(blocks), len(chunks))

    stored = api.put_chunks(document_id, chunks)
    if stored["status"] != "processing":
        logger.info(
            "document_id=%s is already %s; chunks not stored", document_id, stored["status"]
        )
        return
    api.report_document_status(document_id, "ready")


def plan_run(payload: dict) -> None:
    """payload: {run_id, request_text, library: [{id, ref, topic, text, language}]} (api.md #14).

    Safe to repeat: the API stores a plan only while the run is still planning, so a duplicate
    or late delivery never replaces the checklist (stored: false).
    """
    run_id = payload["run_id"]
    settings = get_settings()
    version = settings.plan_prompt_version
    handler = tracing_handler()
    config = {
        "run_name": "plan_run",
        "callbacks": [handler] if handler else [],
        "metadata": {
            # the same session as the run's assessments (A23)
            "langfuse_session_id": f"{settings.langfuse_tracing_environment}-run-{run_id}",
            "langfuse_tags": [version, settings.chat_model],
            "run_id": run_id,
            "prompt_version": version,
            "model": settings.chat_model,
            "library_size": len(payload["library"]),
        },
    }
    try:
        items = plan(chat_model(), payload["request_text"], payload["library"], config, version)
    finally:
        flush_traces()
    result = api.put_plan(run_id, items)
    logger.info(
        "run_id=%s plan saved=%s included=%s excluded=%s dropped=%s",
        run_id,
        result["stored"],
        sum(i["include"] for i in items),
        sum(not i["include"] for i in items),
        result["dropped_requirement_ids"],
    )


def assess_requirement(payload: dict) -> None:
    """payload: {run_id, run_item_id, requirement: {id, ref, topic, text, language}} (api.md #14).

    Safe to repeat: the API replaces the item's finding, or keeps it once reviewed (D2).
    """
    run_item_id = payload["run_item_id"]
    requirement = payload["requirement"]
    settings = get_settings()
    environment = settings.langfuse_tracing_environment
    prompt_version = settings.assess_prompt_version  # the agent's prompt, or the M6 baseline
    handler = tracing_handler()
    config = {
        "run_name": "assess_requirement",
        "callbacks": [handler] if handler else [],
        # Inherited by every node, model and tool call of the trace (spec §5)
        "metadata": {
            # a run's items side by side; run ids repeat across environments, so it is prefixed
            "langfuse_session_id": f"{environment}-run-{payload['run_id']}",
            "langfuse_tags": [prompt_version, settings.chat_model],
            "run_id": payload["run_id"],
            "run_item_id": run_item_id,
            "requirement_id": requirement["id"],
            "requirement_ref": requirement["ref"],
            "prompt_version": prompt_version,
            "model": settings.chat_model,
        },
    }
    build = build_baseline_graph if is_baseline(prompt_version) else build_graph
    graph = build(chat_model(), prompt_version)
    try:
        state = graph.invoke({"requirement": requirement}, config=config)
    except Exception:
        trace_id = handler.last_trace_id if handler else None
        logger.error("run_item_id=%s agent failed trace_id=%s", run_item_id, trace_id)
        raise
    finally:
        flush_traces()

    trace_id = handler.last_trace_id if handler else None
    finding = state["final"].model_dump() | {
        "model": settings.chat_model,
        "prompt_version": prompt_version,
        "trace_id": trace_id,
    }
    stored = api.post_finding(run_item_id, finding)
    logger.info(
        "run_item_id=%s finding saved ai_status=%s tool_calls=%s dropped_quotes=%s updated=%s "
        "trace_id=%s",
        run_item_id,
        stored["ai_status"],
        state["tool_call_count"],
        len(stored["dropped_quotes"]),
        stored["updated"],
        trace_id,
    )


def parse(content: bytes) -> list[Block]:
    """By the file's first bytes, not its name: the API accepted only .pdf and .docx."""
    if content.startswith(b"%PDF"):
        return parse_pdf(content)
    if content.startswith(b"PK"):  # a DOCX is a ZIP archive
        return parse_docx(content)
    raise JobFailed("neither a PDF nor a DOCX", "unsupported_file")


def report_final_failure(job: dict, exc: Exception) -> None:
    """The last attempt failed: tell the API, so nothing stays "processing" or "queued" (spec §9):
    the document becomes failed, the run item failed (retryable from the UI), the plan an empty
    checklist the reviewer fills by hand. ping has nothing to report.

    Never raises: the message must still be released to reach the DLQ.
    """
    job_type = job.get("job_type")
    error_code = exc.error_code if isinstance(exc, JobFailed) else "internal_error"
    try:
        if job_type == "ingest_document":
            api.report_document_status(job["payload"]["document_id"], "failed", error_code)
        elif job_type == "assess_requirement":
            api.report_item_failure(job["payload"]["run_item_id"], error_code)
        elif job_type == "plan_run":
            api.put_plan(job["payload"]["run_id"], [], error_code)
        else:
            return
        logger.info("job_type=%s reported failed error_code=%s", job_type, error_code)
    except Exception:
        logger.exception("could not report the failure of job_id=%s", job.get("job_id"))
