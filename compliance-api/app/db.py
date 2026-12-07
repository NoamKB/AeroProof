"""Database engine. One engine (connection pool) per process."""

from functools import lru_cache

from sqlalchemy import Engine, create_engine

from app.config import get_settings


@lru_cache
def get_engine() -> Engine:
    return create_engine(
        get_settings().database_url,
        pool_pre_ping=True,  # drop dead connections (e.g. after an RDS restart)
        connect_args={"connect_timeout": 3},  # /health must not hang on a dead DB
    )
