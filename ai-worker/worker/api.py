"""HTTP calls to compliance-api, and file downloads through presigned S3 URLs.

The worker's only way to data (spec §4): no DB, no S3 credentials. Every failure becomes a
JobFailed, so the consumer retries the job.
"""

from dataclasses import asdict
from functools import lru_cache

import httpx2

from worker.config import get_settings
from worker.errors import JobFailed
from worker.ingest.chunker import Chunk

API_TIMEOUT_SECONDS = 10
READY_TIMEOUT_SECONDS = 5
DOWNLOAD_TIMEOUT_SECONDS = 60  # a 20 MB manual
CHUNKS_TIMEOUT_SECONDS = 300  # the API embeds every chunk before answering (a few batches)


@lru_cache
def api_client() -> httpx2.Client:
    settings = get_settings()
    return httpx2.Client(
        base_url=settings.api_base_url,
        headers={"Authorization": f"Bearer {settings.service_token}"},
        timeout=API_TIMEOUT_SECONDS,
    )


@lru_cache
def download_client() -> httpx2.Client:
    # A separate client without the Authorization header: the presigned URL carries its own
    # signature, and S3 rejects a request that has both
    return httpx2.Client(timeout=DOWNLOAD_TIMEOUT_SECONDS)


def call_api(method: str, path: str, **kwargs) -> dict:
    try:
        response = api_client().request(method, path, **kwargs)
    except httpx2.HTTPError as exc:  # connection refused, timeout...
        raise JobFailed(f"{method} {path}: {exc}", "api_unreachable") from exc
    if response.is_error:
        raise JobFailed(
            f"{method} {path} -> {response.status_code}: {response.text[:300]}", "api_error"
        )
    return response.json()


def api_ready() -> bool:
    """True if compliance-api answers GET /health with 200 (it is up and reaches its database).

    The consumer asks before each poll, so a job is never received while the API is starting
    or down: a job taken then would fail and use up one of its 3 attempts (runbook §4).
    """
    try:
        return api_client().get("/health", timeout=READY_TIMEOUT_SECONDS).status_code == 200
    except httpx2.HTTPError:  # connection refused, timeout...
        return False


def report_document_status(document_id: int, status: str, error_code: str | None = None) -> str:
    """PUT the new status; returns the status the API has now stored (api.md #8)."""
    body = {"status": status, "error_code": error_code}
    return call_api("PUT", f"/internal/documents/{document_id}/status", json=body)["status"]


def put_chunks(document_id: int, chunks: list[Chunk]) -> dict:
    """PUT all chunks of a document; the API embeds and stores them, replacing older ones.
    Returns {document_id, status, stored}: a status other than processing means another
    delivery of this job already finished, and nothing was stored."""
    body = {"chunks": [asdict(chunk) for chunk in chunks]}
    path = f"/internal/documents/{document_id}/chunks"
    return call_api("PUT", path, json=body, timeout=CHUNKS_TIMEOUT_SECONDS)


def get_download_url(document_id: int) -> str:
    return call_api("GET", f"/internal/documents/{document_id}/download-url")["url"]


def download(url: str) -> bytes:
    try:
        response = download_client().get(url)
        response.raise_for_status()
    except httpx2.HTTPError as exc:
        # Never log the URL: it grants access to the file until it expires. "from None" drops
        # the original error, whose message contains the URL, from the logged traceback.
        status = getattr(getattr(exc, "response", None), "status_code", "no response")
        raise JobFailed(f"download failed ({status})", "download_failed") from None
    return response.content
