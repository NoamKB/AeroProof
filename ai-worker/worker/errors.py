"""Errors: the HTTP error envelope for /health, and JobFailed for jobs.

The envelope is {error: {code, message, request_id}} (spec §6), the same shape as
compliance-api/app/errors.py. Copied, not shared: the services share no code package.
"""

import uuid

from fastapi import Request
from fastapi.responses import JSONResponse


def error_response(request: Request, status_code: int, code: str, message: str) -> JSONResponse:
    # Reuse the caller's request id if it sent one, so logs on both sides match.
    request_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
    return JSONResponse(
        status_code=status_code,
        content={"error": {"code": code, "message": message, "request_id": request_id}},
        headers={"X-Request-ID": request_id},
    )


class JobFailed(Exception):
    """The job could not be done. The message stays in the queue (retry, then the DLQ).

    error_code is what the API stores if this was the last attempt (e.g. download_failed).
    retryable=False: another attempt cannot help (e.g. invalid_model_output after the repair
    attempt, owner decision D3); the consumer treats this attempt as the last one.
    """

    def __init__(self, message: str, error_code: str = "job_failed", retryable: bool = True):
        super().__init__(message)
        self.error_code = error_code
        self.retryable = retryable


class ApiRejected(JobFailed):
    """compliance-api refused the request (4xx other than 401): e.g. an unknown chunk id or an
    empty query from the LLM. Still a JobFailed, so uncaught it fails the job as before; the agent
    tools can catch it and tell the model instead (a retry would not change the answer)."""

    def __init__(self, message: str, status_code: int, code: str | None):
        super().__init__(message, "api_error")
        self.status_code = status_code
        self.code = code  # the envelope's error.code, e.g. chunk_not_found
