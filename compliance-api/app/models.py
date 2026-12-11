"""Database tables (spec §7). The source of truth; Alembic migrations in migrations/ create them.

Status values are plain text columns with a CHECK constraint: easy to read in SQL, and the database
refuses a value the code did not mean. Search indexes on chunks (vector, full-text) came in M3
(migration 0002), with the retrieval code that uses them.
"""

from datetime import datetime

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    MetaData,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TSVECTOR
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

EMBEDDING_DIMENSIONS = 1536  # text-embedding-3-large at 1536 dims (decisions A8)

DOCUMENT_STATUSES = ("queued", "processing", "ready", "failed")
RUN_STATUSES = ("planning", "plan_ready", "running", "completed")
JOB_STATUSES = ("pending", "queued", "done", "failed")  # a run item's assessment job (M7)
FINDING_STATUSES = ("covered", "partial", "possibly_non_compliant", "no_evidence_found")
REVIEW_STATUSES = ("pending", "accepted", "changed", "rejected")


def one_of(column: str, values: tuple[str, ...]) -> str:
    """SQL for a CHECK constraint: column is one of values."""
    allowed = ", ".join(f"'{v}'" for v in values)
    return f"{column} IN ({allowed})"


class Base(DeclarativeBase):
    # Fixed constraint names, so migrations can refer to them (otherwise Postgres invents them)
    metadata = MetaData(
        naming_convention={
            "pk": "pk_%(table_name)s",
            "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
            "uq": "uq_%(table_name)s_%(column_0_N_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
            "ix": "ix_%(table_name)s_%(column_0_name)s",
        }
    )


def created_at_column() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now())


class Requirement(Base):
    """One regulatory requirement, imported from XLSX/CSV (FR-2). Fixed once imported."""

    __tablename__ = "requirements"

    id: Mapped[int] = mapped_column(primary_key=True)
    ref: Mapped[str] = mapped_column(Text, unique=True)  # e.g. a chapter/section; the import key
    topic: Mapped[str] = mapped_column(Text)
    text: Mapped[str] = mapped_column(Text)
    language: Mapped[str] = mapped_column(String(2))  # "he" or "en"
    created_at: Mapped[datetime] = created_at_column()


class Document(Base):
    """One uploaded manual (FR-3). The file itself is in S3 at s3_key."""

    __tablename__ = "documents"
    __table_args__ = (CheckConstraint(one_of("status", DOCUMENT_STATUSES), name="status"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(Text)
    doc_type: Mapped[str | None] = mapped_column(Text)  # OM-A, OM-D, QA...
    language: Mapped[str | None] = mapped_column(String(2))
    s3_key: Mapped[str] = mapped_column(Text)
    sha256: Mapped[str] = mapped_column(String(64), unique=True)  # same file twice → 409
    status: Mapped[str] = mapped_column(Text, server_default="queued")
    error_code: Mapped[str | None] = mapped_column(Text)  # set when status is failed
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class Chunk(Base):
    """A searchable piece of a document, written by ingestion (M3): one chunk per level-2 item
    of a manual (e.g. 8.3.b with its sub-items), or one page of a PDF. The manual is the
    document's doc_type, so a citation is doc_type + section_path, e.g. OM-A 8.3.b."""

    __tablename__ = "chunks"
    __table_args__ = (
        # Approximate nearest-neighbour index for cosine distance (the <=> operator)
        Index(
            "ix_chunks_embedding",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
        Index("ix_chunks_tsv", "tsv", postgresql_using="gin"),  # full-text: tsv @@ query
        Index("ix_chunks_paths", "paths", postgresql_using="gin"),  # resolve: path = ANY(paths)
        Index("ix_chunks_document_id_seq", "document_id", "seq"),  # a section's chunks in order
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), index=True
    )
    seq: Mapped[int]  # position in the document, from 0
    section_path: Mapped[str] = mapped_column(Text)  # e.g. 8.3.b, without the manual (A15)
    # Every path inside the chunk (8.3.b, 8.3.b.i, 8.3.b.ii.(A)...): a reference to a nested
    # item finds its chunk, and a reference to a path that does not exist finds nothing
    paths: Mapped[list[str]] = mapped_column(ARRAY(Text))
    context: Mapped[str] = mapped_column(Text)  # OM-A > 8 Operating Procedures > 8.3 Flight...
    page: Mapped[int | None]  # PDF only; null for DOCX
    text: Mapped[str] = mapped_column(Text)
    embedding: Mapped[list[float] | None] = mapped_column(Vector(EMBEDDING_DIMENSIONS))
    tsv: Mapped[str | None] = mapped_column(TSVECTOR)  # to_tsvector('english', context + text)


class Run(Base):
    """One assessment run, started from a plain-language request (FR-4)."""

    __tablename__ = "runs"
    __table_args__ = (CheckConstraint(one_of("status", RUN_STATUSES), name="status"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    request_text: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, server_default="planning")
    error_code: Mapped[str | None] = mapped_column(Text)  # planning failed: checklist by hand
    created_by: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = created_at_column()


class RunItem(Base):
    """One requirement in a run's checklist, and the state of its assessment job."""

    __tablename__ = "run_items"
    __table_args__ = (
        UniqueConstraint("run_id", "requirement_id"),
        CheckConstraint(one_of("job_status", JOB_STATUSES), name="job_status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"))
    requirement_id: Mapped[int] = mapped_column(ForeignKey("requirements.id"))
    included: Mapped[bool] = mapped_column(server_default="true")
    planner_reason: Mapped[str | None] = mapped_column(Text)
    job_status: Mapped[str] = mapped_column(Text, server_default="pending")
    error_code: Mapped[str | None] = mapped_column(Text)  # set when job_status is failed
    attempts: Mapped[int] = mapped_column(server_default="0")  # retries asked by the reviewer


class Finding(Base):
    """The assessment of one run item. At most one per run item, so a redelivered job updates it."""

    __tablename__ = "findings"
    __table_args__ = (
        CheckConstraint(one_of("ai_status", FINDING_STATUSES), name="ai_status"),
        CheckConstraint(one_of("review_status", REVIEW_STATUSES), name="review_status"),
        CheckConstraint(
            f"final_status IS NULL OR {one_of('final_status', FINDING_STATUSES)}",
            name="final_status",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    run_item_id: Mapped[int] = mapped_column(
        ForeignKey("run_items.id", ondelete="CASCADE"), unique=True
    )
    ai_status: Mapped[str] = mapped_column(Text)
    obligations: Mapped[list] = mapped_column(JSONB)  # labels, quotes, queries tried
    rationale: Mapped[str] = mapped_column(Text)
    suggested_fix: Mapped[str | None] = mapped_column(Text)
    model: Mapped[str] = mapped_column(Text)
    prompt_version: Mapped[str] = mapped_column(Text)
    trace_id: Mapped[str | None] = mapped_column(Text)
    review_status: Mapped[str] = mapped_column(Text, server_default="pending")
    final_status: Mapped[str | None] = mapped_column(Text)
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = created_at_column()


class Evidence(Base):
    """A verified quote from a chunk, supporting one obligation of a finding."""

    __tablename__ = "evidence"

    id: Mapped[int] = mapped_column(primary_key=True)
    finding_id: Mapped[int] = mapped_column(
        ForeignKey("findings.id", ondelete="CASCADE"), index=True
    )
    chunk_id: Mapped[int] = mapped_column(ForeignKey("chunks.id"))
    obligation_idx: Mapped[int]
    quote: Mapped[str] = mapped_column(Text)


class ReviewEvent(Base):
    """One review action on a finding: who, before, after, when (FR-8)."""

    __tablename__ = "review_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    finding_id: Mapped[int] = mapped_column(
        ForeignKey("findings.id", ondelete="CASCADE"), index=True
    )
    actor: Mapped[str] = mapped_column(Text)
    before: Mapped[dict] = mapped_column(JSONB)
    after: Mapped[dict] = mapped_column(JSONB)
    at: Mapped[datetime] = created_at_column()
