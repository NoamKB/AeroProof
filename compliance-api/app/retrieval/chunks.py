"""PUT /internal/documents/{id}/chunks: store a document's chunks, replacing any it had.

Called by the ingest job after parsing and chunking, before it reports `ready`. Safe to repeat
(at-least-once delivery, docs/api.md "Known limitations"):
- the chunks *replace* the document's previous ones, so two copies of a job never duplicate them;
- only a `processing` document accepts chunks; anything else is a stale or duplicate job:
  200 with nothing changed, like the status rules (decisions R17).

Order: check the status → embed (slow: seconds to a minute, no lock held, no transaction open)
→ lock the document row → check the status again (another copy may have finished meanwhile)
→ delete + insert + fill tsv → commit. The delete and the insert are one transaction: a search
never sees the document with no chunks or with two sets.
"""

import logging
from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, insert, select, text
from sqlalchemy.orm import Session

from app.auth import require_service
from app.db import get_session
from app.internal import get_document_or_404
from app.models import Chunk
from app.retrieval.embeddings import embedded_text, get_embedder

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/internal", dependencies=[Depends(require_service)])
SessionDep = Annotated[Session, Depends(get_session)]

# Full-text: the `english` configuration (stems, drops stop words); see decisions A18
FILL_TSV = text(
    "UPDATE chunks SET tsv = to_tsvector('english', context || ' ' || text) "
    "WHERE document_id = :document_id"
)


class ChunkIn(BaseModel):
    seq: int = Field(ge=0)
    section_path: str = Field(min_length=1)
    paths: list[str] = Field(min_length=1)
    context: str  # without the manual: the API adds the document's doc_type
    page: int | None = None
    text: str = Field(min_length=1)


class ChunksIn(BaseModel):
    chunks: list[ChunkIn] = Field(min_length=1)


class ChunksOut(BaseModel):
    document_id: int
    status: str  # the document's status; anything but processing: nothing was changed
    stored: int  # chunks the document has now


def full_context(doc_type: str | None, context: str) -> str:
    """OM-A > 8 Operating Procedures > 8.3 Flight Procedures (decisions A16)."""
    return " > ".join(part for part in (doc_type, context) if part)


def count_chunks(session: Session, document_id: int) -> int:
    query = select(func.count()).select_from(Chunk).where(Chunk.document_id == document_id)
    return session.scalar(query)


@router.put("/documents/{document_id}/chunks", response_model=ChunksOut)
def replace_chunks(
    document_id: int,
    body: ChunksIn,
    session: SessionDep,
    embedder: Annotated[object, Depends(get_embedder)],
) -> ChunksOut:
    document = get_document_or_404(session, document_id)
    if document.status != "processing":  # stale job: do not spend an embedding call
        return ChunksOut(
            document_id=document_id,
            status=document.status,
            stored=count_chunks(session, document_id),
        )
    doc_type = document.doc_type
    session.rollback()  # end the read transaction: none stays open during the slow embedding

    contexts = [full_context(doc_type, chunk.context) for chunk in body.chunks]
    vectors = embedder.embed(
        [embedded_text(ctx, chunk.text) for ctx, chunk in zip(contexts, body.chunks, strict=True)]
    )

    # FOR UPDATE: waits for, then excludes, a status update or another copy of this job
    document = get_document_or_404(session, document_id, lock=True)
    if document.status != "processing":  # checked again: may have changed while embedding
        logger.info("chunks for document_id=%s ignored: now %s", document_id, document.status)
        status = document.status
        session.commit()
        return ChunksOut(
            document_id=document_id, status=status, stored=count_chunks(session, document_id)
        )

    rows = [
        {
            "document_id": document_id,
            "seq": chunk.seq,
            "section_path": chunk.section_path,
            "paths": chunk.paths,
            "context": ctx,
            "page": chunk.page,
            "text": chunk.text,
            "embedding": vector,
        }
        for chunk, ctx, vector in zip(body.chunks, contexts, vectors, strict=True)
    ]
    replaced = session.execute(delete(Chunk).where(Chunk.document_id == document_id)).rowcount
    session.execute(insert(Chunk), rows)
    session.execute(FILL_TSV, {"document_id": document_id})
    session.commit()
    logger.info("document_id=%s chunks stored=%s replaced=%s", document_id, len(rows), replaced)
    return ChunksOut(document_id=document_id, status="processing", stored=len(rows))
