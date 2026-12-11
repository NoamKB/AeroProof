"""Section endpoints for the agent's read_section and follow_reference tools (spec §5).

GET /internal/chunks/{id}/section: the level-1 section around a chunk (e.g. all of 8.3 for a
chunk of 8.3.b), so the agent can check conditions and exceptions next to its evidence.
GET /internal/sections/resolve?ref=&from=: the section or nested item a typed reference points
to (decisions A12, A20).

Both answer with whole chunks, each with its chunk_id: a quote the agent takes from them is
verified against, and cited as, that chunk (decisions A5). At most SECTION_MAX_CHARS of text
around the requested chunk, `truncated` when more exists (decisions A19).
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.auth import require_reviewer, require_service
from app.db import get_session
from app.errors import ApiError
from app.models import Chunk, Document
from app.retrieval.references import parse_reference, path_variants

router = APIRouter(prefix="/internal", dependencies=[Depends(require_service)])
SessionDep = Annotated[Session, Depends(get_session)]

SECTION_MAX_CHARS = 12000  # about 3,000 tokens: room for the agent's other tool results


class SectionChunk(BaseModel):
    chunk_id: int
    section_path: str
    page: int | None
    text: str


class SectionOut(BaseModel):
    found: bool = True
    reason: str | None = None  # why not found
    document_id: int | None = None
    doc_type: str | None = None
    title: str | None = None
    section_path: str | None = None  # what was read or resolved, e.g. 8.3 or 8.3.n
    context: str | None = None
    truncated: bool = False
    chunks: list[SectionChunk] = []


def under(path: str):
    """Chunks at `path` or below it: 8.3 → 8.3, 8.3.a, 8.3.b.ii... (never 8.30)."""
    return or_(
        Chunk.section_path == path, Chunk.section_path.startswith(f"{path}.", autoescape=True)
    )


def around(chunks: list[Chunk], center: int, max_chars: int) -> tuple[list[Chunk], bool]:
    """The chunk at `center` plus its neighbours, one after then one before, up to max_chars.
    Returns the chunks kept and whether any were left out."""
    first = last = center
    total = len(chunks[center].text)
    grown = True
    while grown:
        grown = False
        if last + 1 < len(chunks) and total + len(chunks[last + 1].text) <= max_chars:
            last += 1
            total += len(chunks[last].text)
            grown = True
        if first > 0 and total + len(chunks[first - 1].text) <= max_chars:
            first -= 1
            total += len(chunks[first].text)
            grown = True
    return chunks[first : last + 1], first > 0 or last < len(chunks) - 1


def section_out(document: Document, path: str, chunks: list[Chunk], center: int = 0) -> SectionOut:
    kept, truncated = around(chunks, center, SECTION_MAX_CHARS)
    return SectionOut(
        document_id=document.id,
        doc_type=document.doc_type,
        title=document.title,
        section_path=path,
        context=chunks[center].context,
        truncated=truncated,
        chunks=[
            SectionChunk(chunk_id=c.id, section_path=c.section_path, page=c.page, text=c.text)
            for c in kept
        ],
    )


@router.get("/chunks/{chunk_id}/section", response_model=SectionOut)
def read_section(chunk_id: int, session: SessionDep) -> SectionOut:
    chunk = session.get(Chunk, chunk_id)
    if chunk is None:
        raise ApiError(404, "chunk_not_found", f"No chunk {chunk_id}")
    document = session.get(Document, chunk.document_id)
    section = ".".join(chunk.section_path.split(".")[:2])  # 8.3.b.ii → 8.3; page 3 → page 3
    chunks = list(
        session.scalars(
            select(Chunk)
            .where(Chunk.document_id == document.id, under(section))
            .order_by(Chunk.seq)
        )
    )
    return section_out(document, section, chunks, center=chunks.index(chunk))


# The same section for the reviewer: a verified quote links to its full section text (FR-7)
public_router = APIRouter(dependencies=[Depends(require_reviewer)])
public_router.add_api_route(
    "/chunks/{chunk_id}/section", read_section, methods=["GET"], response_model=SectionOut
)


def normalized(value):
    """Manual name without spaces, dashes or case: OM-A, om a, OMA → OMA."""
    return func.upper(func.regexp_replace(value, "[^A-Za-z0-9]", "", "g"))


def not_found(reason: str) -> SectionOut:
    return SectionOut(found=False, reason=reason)


@router.get("/sections/resolve", response_model=SectionOut)
def resolve(
    session: SessionDep,
    ref: Annotated[str, Query(min_length=1, max_length=200)],
    from_chunk: Annotated[int | None, Query(alias="from")] = None,
) -> SectionOut:
    """Never an error for a reference that leads nowhere (review focus #4): found=false with a
    reason, and the agent may search instead."""
    reference = parse_reference(ref)
    if reference.path is None:
        return not_found(reference.reason)

    if reference.doc_type is None:  # "section 2.2 above": the manual it was read in
        origin = session.get(Chunk, from_chunk) if from_chunk is not None else None
        if origin is None:
            return not_found("no manual named and no valid `from` chunk")
        documents = [session.get(Document, origin.document_id)]
    else:
        # One version of each manual (decisions A20): two ready documents with the same
        # doc_type are ambiguous, never resolved by picking one
        wanted = reference.doc_type.replace("-", "")
        documents = list(
            session.scalars(
                select(Document).where(
                    Document.status == "ready", normalized(Document.doc_type) == wanted
                )
            )
        )
        if not documents:
            return not_found(f"manual {reference.doc_type} is not loaded")
        if len(documents) > 1:
            return not_found(
                f"ambiguous: {len(documents)} ready documents are {reference.doc_type}"
            )
    [document] = documents

    # The path as written first; on a miss, the same path with a label written with or without
    # its parentheses (8.3.b.ix.B ↔ 8.3.b.ix.(B)). A path that exists in no form stays not found
    for path in path_variants(reference.path):
        chunks = chunks_at(session, document.id, path)
        if chunks:
            return section_out(document, path, chunks)
    return not_found(f"{reference.path} does not exist in {document.doc_type}")


def chunks_at(session: Session, document_id: int, path: str) -> list[Chunk]:
    return list(
        session.scalars(
            select(Chunk)
            .where(
                Chunk.document_id == document_id,
                # A nested item inside a chunk (8.3.n.ii in chunk 8.3.n), or a whole section.
                # paths @> ARRAY[path] can use the GIN index (= ANY(paths) cannot)
                or_(Chunk.paths.contains([path]), under(path)),
            )
            .order_by(Chunk.seq)
        )
    )
