"""Error envelope (spec §6): every non-2xx is {error: {code, message, request_id, details?}}.

Handlers raise ApiError. register_error_handlers() also converts FastAPI's own errors (invalid
input, unknown path, unexpected exception), which would otherwise answer {"detail": ...}.
"""

import logging
import uuid

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

logger = logging.getLogger(__name__)


class ApiError(Exception):
    """Raise from a handler or dependency to answer with the error envelope."""

    def __init__(self, status_code: int, code: str, message: str, details: dict | None = None):
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details


def error_response(
    request: Request, status_code: int, code: str, message: str, details: dict | None = None
) -> JSONResponse:
    # Reuse the caller's request id if it sent one, so logs on both sides match.
    request_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
    error = {"code": code, "message": message, "request_id": request_id}
    if details is not None:
        error["details"] = details
    headers = {"X-Request-ID": request_id}
    if status_code == 401:
        headers["WWW-Authenticate"] = "Bearer"  # HTTP: a 401 names the expected auth scheme
    return JSONResponse(status_code=status_code, content={"error": error}, headers=headers)


def register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def api_error(request: Request, exc: ApiError):
        return error_response(request, exc.status_code, exc.code, exc.message, exc.details)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        # Field and reason only: never echo the input (it may be a password)
        problems = "; ".join(
            f"{'.'.join(str(part) for part in e['loc'])}: {e['msg']}" for e in exc.errors()
        )
        return error_response(request, 422, "validation_error", problems)

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException):
        # Raised by the framework itself: unknown path (404), wrong method (405)
        code = {404: "not_found", 405: "method_not_allowed"}.get(exc.status_code, "http_error")
        return error_response(request, exc.status_code, code, str(exc.detail))

    @app.exception_handler(Exception)
    async def unexpected_error(request: Request, exc: Exception):
        logger.exception("unhandled error on %s %s", request.method, request.url.path)
        return error_response(request, 500, "internal_error", "Internal server error")
