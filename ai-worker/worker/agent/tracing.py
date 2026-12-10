"""Langfuse tracing for the assessment agent (spec §5: every LLM and tool call is traced).

One trace per assess_requirement job. The LangChain callback handler records the graph's nodes,
each model call (tokens, latency) and each tool call; the job's metadata (run_id,
requirement_id, prompt_version...) is inherited by every one of them.

Without LANGFUSE_PUBLIC_KEY / LANGFUSE_SECRET_KEY the agent still runs, untraced (tests, a local
stack without keys). A Langfuse outage never fails a job: the SDK sends in the background and
logs its own errors.
"""

import logging
from functools import lru_cache

from langfuse import Langfuse
from langfuse.langchain import CallbackHandler

from worker.config import get_settings

logger = logging.getLogger(__name__)


@lru_cache
def langfuse_client() -> Langfuse | None:
    settings = get_settings()
    if not (settings.langfuse_public_key and settings.langfuse_secret_key):
        logger.warning("LANGFUSE_PUBLIC_KEY or LANGFUSE_SECRET_KEY not set; agent runs untraced")
        return None
    return Langfuse(
        public_key=settings.langfuse_public_key,
        secret_key=settings.langfuse_secret_key,
        base_url=settings.langfuse_host,
        environment=settings.langfuse_tracing_environment,
    )


def tracing_handler() -> CallbackHandler | None:
    """A new handler per job: it remembers the id of the trace it wrote (last_trace_id)."""
    if langfuse_client() is None:
        return None
    return CallbackHandler(public_key=get_settings().langfuse_public_key)


def flush_traces() -> None:
    """Send what is buffered now: the worker may stop before the background export runs."""
    client = langfuse_client()
    if client is None:
        return
    try:
        client.flush()
    except Exception:
        logger.exception("could not flush Langfuse traces")
