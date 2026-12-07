"""Error envelope: every non-2xx response is {error: {code, message, request_id}} (spec §6).

Same shape as compliance-api/app/errors.py. Copied, not shared: the services are deployed
separately and share no code package.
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
