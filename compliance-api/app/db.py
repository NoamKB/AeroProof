"""Database engine and sessions. One engine (connection pool) per process."""

from collections.abc import Iterator
from functools import lru_cache

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session

from app.config import get_settings


@lru_cache
def get_engine() -> Engine:
    return create_engine(
        get_settings().database_url,
        pool_pre_ping=True,  # drop dead connections (e.g. after an RDS restart)
        connect_args={"connect_timeout": 3},  # /health must not hang on a dead DB
    )


def get_session() -> Iterator[Session]:
    """FastAPI dependency: one session per request, closed afterwards.

    Handlers call session.commit() themselves; anything not committed is rolled back on close.
    """
    with Session(get_engine()) as session:
        yield session
