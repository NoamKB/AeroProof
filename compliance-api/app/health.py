"""GET /health: is the service up, and can it reach its database?"""

import logging

from fastapi import APIRouter, Depends, Request
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.config import get_settings
from app.db import get_engine
from app.errors import error_response

logger = logging.getLogger(__name__)
router = APIRouter()


def check_database() -> bool:
    """True if a trivial query succeeds. A dependency, so tests can replace it."""
    try:
        with get_engine().connect() as conn:
            conn.execute(text("SELECT 1"))
        return True
    except SQLAlchemyError as exc:
        logger.warning("database check failed: %s", exc)
        return False


@router.get("/health")
def health(request: Request, db_ok: bool = Depends(check_database)):
    if not db_ok:
        return error_response(request, 503, "db_unavailable", "Database is not reachable")
    return {
        "status": "ok",
        "service": "compliance-api",
        "version": get_settings().git_sha,
        "db": "ok",
    }
