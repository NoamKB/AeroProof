"""Shared test fixtures.

Tests that need a database use `db_session`. The first one starts a throwaway PostgreSQL + pgvector
container (the same image as local development) and runs the Alembic migrations on it, so the
tests check the real schema. Needs Docker; tests that do not use the database never start it.
"""

from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.orm import Session
from testcontainers.community.postgres import PostgresContainer

from app.config import get_settings
from app.db import get_engine
from app.models import Base

ALEMBIC_INI = Path(__file__).parents[1] / "alembic.ini"


def alembic_config(database_url: str) -> Config:
    config = Config(str(ALEMBIC_INI))
    config.set_main_option("sqlalchemy.url", database_url)
    return config


@pytest.fixture(scope="session")
def database_url(monkeypatch_session):
    """A migrated, empty database for the whole test session. The app is pointed at it."""
    with PostgresContainer("pgvector/pgvector:pg16", driver="psycopg") as postgres:
        url = postgres.get_connection_url()
        command.upgrade(alembic_config(url), "head")

        # The app reads DATABASE_URL once and caches it: set it, then drop the cached objects
        monkeypatch_session.setenv("DATABASE_URL", url)
        get_settings.cache_clear()
        get_engine.cache_clear()
        yield url
        get_engine().dispose()
        get_settings.cache_clear()
        get_engine.cache_clear()


@pytest.fixture(scope="session")
def monkeypatch_session():
    """pytest's monkeypatch, for session-scoped fixtures (the built-in one is per test)."""
    with pytest.MonkeyPatch.context() as mp:
        yield mp


@pytest.fixture
def alembic_cfg(database_url) -> Config:
    """Alembic config for the test database, for tests that run migrations themselves."""
    return alembic_config(database_url)


@pytest.fixture
def db_session(database_url):
    """A session on the test database. Every table is emptied after the test."""
    with Session(get_engine()) as session:
        yield session
    tables = ", ".join(Base.metadata.tables)
    with get_engine().begin() as conn:
        conn.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
