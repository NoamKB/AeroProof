"""The schema: migrations match the models, and the constraints M2 relies on hold."""

import pytest
from alembic import command
from sqlalchemy import inspect, select, text
from sqlalchemy.exc import IntegrityError

from app.db import get_engine
from app.models import Base, Chunk, Document, Finding, Requirement, Run, RunItem


def test_migration_creates_vector_extension_and_all_tables(database_url):
    with get_engine().connect() as conn:
        extension = conn.execute(text("SELECT 1 FROM pg_extension WHERE extname = 'vector'"))
        assert extension.scalar() == 1  # decisions R6: the first migration creates it

    tables = set(inspect(get_engine()).get_table_names())
    assert set(Base.metadata.tables) <= tables


def test_models_and_migrations_agree(alembic_cfg):
    # Fails if a model was changed without a migration (or the reverse)
    command.check(alembic_cfg)


def test_downgrade_and_upgrade_again(alembic_cfg):
    command.downgrade(alembic_cfg, "base")
    command.upgrade(alembic_cfg, "head")


def make_document(sha256: str = "a" * 64) -> Document:
    return Document(title="OM-A", s3_key="documents/1/om-a.docx", sha256=sha256)


def test_new_document_is_queued(db_session):
    db_session.add(make_document())
    db_session.commit()

    assert db_session.scalars(select(Document.status)).one() == "queued"


def test_same_file_twice_is_rejected(db_session):
    # Upload returns 409 for a duplicate file; the database is what guarantees it (FR-3)
    db_session.add(make_document())
    db_session.commit()

    db_session.add(make_document())
    with pytest.raises(IntegrityError):
        db_session.commit()


def test_unknown_document_status_is_rejected(db_session):
    document = make_document()
    document.status = "done"
    db_session.add(document)
    with pytest.raises(IntegrityError):
        db_session.commit()


def test_one_finding_per_run_item(db_session):
    # A redelivered assessment job must update the finding, never add a second one (spec §6)
    requirement = Requirement(ref="8.3.1", topic="Training", text="...", language="en")
    run = Run(request_text="Check crew training", created_by="reviewer")
    db_session.add_all([requirement, run])
    db_session.flush()
    item = RunItem(run_id=run.id, requirement_id=requirement.id)
    db_session.add(item)
    db_session.flush()

    def finding() -> Finding:
        return Finding(
            run_item_id=item.id,
            ai_status="covered",
            obligations=[],
            rationale="...",
            model="test",
            prompt_version="v1",
        )

    db_session.add(finding())
    db_session.commit()
    db_session.add(finding())
    with pytest.raises(IntegrityError):
        db_session.commit()


def test_embedding_round_trip(db_session):
    document = make_document()
    db_session.add(document)
    db_session.flush()
    vector = [0.5] * 1536
    chunk = Chunk(
        document_id=document.id,
        seq=0,
        section_path="1",
        paths=["1"],
        context="OM-A > 1 General",
        text="t",
        embedding=vector,
    )
    db_session.add(chunk)
    db_session.commit()

    stored = db_session.scalars(select(Chunk.embedding)).one()
    assert list(stored) == vector
