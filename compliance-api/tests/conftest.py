"""Shared test fixtures.

Tests that need a database use `db_session`. The first one starts a throwaway PostgreSQL + pgvector
container (the same image as local development) and runs the Alembic migrations on it, so the
tests check the real schema. Needs Docker; tests that do not use the database never start it.

Endpoint tests use `api`: a client logged in as the reviewer, on the test database and on a fake
S3 + SQS (moto, in memory). `worker_api` is the same client, also accepted on /internal/*, with
the fake embedder (no OpenAI calls in tests).
"""

from pathlib import Path
from types import SimpleNamespace

import boto3
import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from moto import mock_aws
from sqlalchemy import text
from sqlalchemy.orm import Session
from testcontainers.community.postgres import PostgresContainer

from app.auth import require_reviewer, require_service
from app.aws import s3_client, sqs_client
from app.config import get_settings
from app.db import get_engine
from app.main import app
from app.models import Base, Chunk, Document, Requirement
from app.retrieval.embeddings import FakeEmbedder, get_embedder

REGION = "eu-north-1"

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


def clear_cached_clients() -> None:
    for cached in (get_settings, s3_client, sqs_client):
        cached.cache_clear()


@pytest.fixture
def aws(monkeypatch):
    """Fake S3 + SQS with the API's bucket and queue. Yields boto3 clients to inspect them."""
    for name in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"):
        monkeypatch.setenv(name, "testing")
    monkeypatch.delenv("AWS_ENDPOINT_URL", raising=False)  # moto intercepts; no endpoint
    with mock_aws():
        s3 = boto3.client("s3", region_name=REGION)
        s3.create_bucket(
            Bucket="test-documents", CreateBucketConfiguration={"LocationConstraint": REGION}
        )
        sqs = boto3.client("sqs", region_name=REGION)
        queue_url = sqs.create_queue(QueueName="test-jobs")["QueueUrl"]
        monkeypatch.setenv("S3_BUCKET", "test-documents")
        monkeypatch.setenv("SQS_QUEUE_URL", queue_url)
        clear_cached_clients()
        yield {"s3": s3, "sqs": sqs, "queue_url": queue_url, "bucket": "test-documents"}
    clear_cached_clients()


@pytest.fixture
def api(db_session, aws):
    """A client logged in as the reviewer (auth itself is tested in test_auth.py)."""
    app.dependency_overrides[require_reviewer] = lambda: "reviewer"
    yield TestClient(app)
    app.dependency_overrides.clear()


@pytest.fixture
def worker_api(api):
    """`api`, also accepted on /internal/* (the token itself is tested in test_auth.py), with
    deterministic fake embeddings instead of OpenAI."""
    app.dependency_overrides[require_service] = lambda: None
    app.dependency_overrides[get_embedder] = FakeEmbedder
    return api


LIBRARY_CHUNK_TEXT = "b. Contingency fuel is 5% of the planned trip fuel."


@pytest.fixture
def library(db_session):
    """Three requirements, one ready manual with one chunk."""
    requirements = [
        Requirement(ref=f"EVAL-L{i}", topic="Fuel", text=f"Requirement {i}.", language="en")
        for i in (1, 2, 3)
    ]
    document = Document(title="OM-A", doc_type="OM-A", s3_key="k", sha256="0" * 64, status="ready")
    db_session.add_all([*requirements, document])
    db_session.flush()
    chunk = Chunk(
        document_id=document.id, seq=0, section_path="2.1.b", paths=["2.1.b"],
        context="OM-A > 2 Fuel", page=None, text=LIBRARY_CHUNK_TEXT,
    )  # fmt: skip
    db_session.add(chunk)
    db_session.commit()
    return SimpleNamespace(ids=[r.id for r in requirements], chunk_id=chunk.id)
