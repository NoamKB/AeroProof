"""HTTP calls to compliance-api, and file downloads through presigned S3 URLs.

The worker's only way to data (spec §4): no DB, no S3 credentials. Every failure becomes a
JobFailed, so the consumer retries the job.
"""

from dataclasses import asdict
from functools import lru_cache

import httpx2

from worker.config import get_settings
from worker.errors import ApiRejected, JobFailed
from worker.ingest.chunker import Chunk

API_TIMEOUT_SECONDS = 10
READY_TIMEOUT_SECONDS = 5
DOWNLOAD_TIMEOUT_SECONDS = 60  # a 20 MB manual
CHUNKS_TIMEOUT_SECONDS = 300  # the API embeds every chunk before answering (a few batches)
SEARCH_TIMEOUT_SECONDS = 30  # the API embeds the query (one OpenAI call) before searching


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
        message = f"{method} {path} -> {response.status_code}: {response.text[:300]}"
        # 401 is our configuration (the service token), not the request: it fails the job
        if 400 <= response.status_code < 500 and response.status_code != 401:
            raise ApiRejected(message, response.status_code, error_code(response))
        raise JobFailed(message, "api_error")
    return response.json()


def error_code(response: httpx2.Response) -> str | None:
    """error.code from the API's envelope ({error: {code, message, request_id}})."""
    try:
        return response.json()["error"]["code"]
    except (ValueError, KeyError, TypeError):
        return None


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


# --- assessment agent (M5): its three tools, and the result -----------------------------------


def search(query: str, top_k: int = 8) -> list[dict]:
    """Hybrid search over every ready manual (api.md #10). Best first; each result has chunk_id,
    doc_type, section_path, context, text and the ranks."""
    body = {"query": query, "top_k": top_k}
    return call_api("POST", "/internal/search", json=body, timeout=SEARCH_TIMEOUT_SECONDS)[
        "results"
    ]


def read_section(chunk_id: int) -> dict:
    """The level-1 section around a chunk (api.md #11). An unknown chunk_id → ApiRejected
    (code chunk_not_found)."""
    return call_api("GET", f"/internal/chunks/{chunk_id}/section")


def resolve_reference(ref: str, from_chunk: int | None = None) -> dict:
    """The section a typed reference points to (api.md #12). A reference that leads nowhere is
    not an error: {found: false, reason}."""
    params = {"ref": ref} | ({"from": from_chunk} if from_chunk is not None else {})
    return call_api("GET", "/internal/sections/resolve", params=params)


def report_item_failure(run_item_id: int, error_code: str) -> dict:
    """The assessment's last attempt failed (api.md #19). A finished item is kept by the API."""
    body = {"error_code": error_code}
    return call_api("POST", f"/internal/run-items/{run_item_id}/failure", json=body)


def put_plan(run_id: int, items: list[dict], error_code: str | None = None) -> dict:
    """The planner's proposal, or an empty one with the error code (api.md #15). A run no longer
    planning keeps its checklist: `stored` is false."""
    body = {"items": items, "error_code": error_code}
    return call_api("PUT", f"/internal/runs/{run_id}/plan", json=body)


def post_finding(run_item_id: int, finding: dict) -> dict:
    """Hand the agent's proposal to the API, which verifies quotes, derives the status and stores
    it (api.md #13). Safe to repeat: the finding is replaced, or kept once reviewed."""
    return call_api("POST", f"/internal/run-items/{run_item_id}/finding", json=finding)
