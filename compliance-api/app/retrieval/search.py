"""POST /internal/search: hybrid search over all ready manuals (decisions A4, Q2).

Two rankings of the same chunks, merged by Reciprocal Rank Fusion:
- vector: cosine distance between the query's embedding and each chunk's (meaning; works
  across Hebrew and English, decisions A8);
- full-text: Postgres `english` configuration, any query word may match (OR), ranked by
  ts_rank_cd (exact terms such as "NVG" or "MEL" that an embedding can blur).
Full-text does not translate: a Hebrew query finds no English words, so for it the result is
in effect vector-only. The agent writes its queries in the corpus language (M5, decisions A18).

RRF: score(chunk) = sum over the rankings it appears in of 1 / (RRF_K + rank). Only ranks are
used, never the raw scores, so a cosine distance and a ts_rank never need calibrating against
each other; a chunk near the top of either list rises.
"""

from collections import defaultdict
from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.auth import require_service
from app.db import get_session
from app.models import Chunk, Document
from app.retrieval.embeddings import get_embedder

router = APIRouter(prefix="/internal", dependencies=[Depends(require_service)])
SessionDep = Annotated[Session, Depends(get_session)]

CANDIDATES = 50  # taken from each ranking before fusion
RRF_K = 60  # the usual constant: damps the difference between rank 1 and rank 2
DEFAULT_TOP_K = 8
HNSW_EF_SEARCH = 100  # HNSW returns at most ef_search rows (default 40): keep it ≥ CANDIDATES

# The query's words, stemmed and without stop words by the `english` configuration, joined
# with | (OR). Each lexeme is quoted, so characters such as ':' or '&' in it are not operators.
# No lexeme left (only stop words) → NULL → no full-text hits.
FULL_TEXT_RANKING = text(
    """
    SELECT c.id
    FROM chunks c
    JOIN documents d ON d.id = c.document_id,
         to_tsquery('simple', (
             SELECT string_agg(quote_literal(lexeme), ' | ')
             FROM unnest(tsvector_to_array(to_tsvector('english', :query))) AS lexeme
         )) AS q
    WHERE d.status = 'ready' AND c.tsv @@ q
    ORDER BY ts_rank_cd(c.tsv, q) DESC, c.id
    LIMIT :limit
    """
)


class SearchIn(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    top_k: int = Field(DEFAULT_TOP_K, ge=1, le=20)


class SearchResult(BaseModel):
    chunk_id: int
    document_id: int
    doc_type: str | None
    title: str
    section_path: str  # cite as doc_type + section_path, e.g. OM-A 8.3.b
    context: str
    page: int | None
    text: str
    score: float  # RRF score
    vector_rank: int | None  # 1 = closest; None: not in the vector candidates
    text_rank: int | None  # None: no query word in the chunk


class SearchOut(BaseModel):
    results: list[SearchResult]


def rrf(rankings: list[list[int]], k: int = RRF_K) -> list[tuple[int, float]]:
    """Fuse ranked lists of chunk ids: [(chunk_id, score)], best first; ties by chunk id."""
    scores: dict[int, float] = defaultdict(float)
    for ranking in rankings:
        for rank, chunk_id in enumerate(ranking, start=1):
            scores[chunk_id] += 1 / (k + rank)
    return sorted(scores.items(), key=lambda item: (-item[1], item[0]))


def vector_ranking(session: Session, query_vector: list[float], limit: int) -> list[int]:
    session.execute(text(f"SET LOCAL hnsw.ef_search = {HNSW_EF_SEARCH}"))
    query = (
        select(Chunk.id)
        .join(Document)
        .where(Document.status == "ready", Chunk.embedding.is_not(None))
        .order_by(Chunk.embedding.cosine_distance(query_vector), Chunk.id)
        .limit(limit)
    )
    return list(session.scalars(query))


def full_text_ranking(session: Session, query: str, limit: int) -> list[int]:
    return list(session.scalars(FULL_TEXT_RANKING, {"query": query, "limit": limit}))


@router.post("/search", response_model=SearchOut)
def search(
    body: SearchIn, session: SessionDep, embedder: Annotated[object, Depends(get_embedder)]
) -> SearchOut:
    [query_vector] = embedder.embed([body.query])
    by_vector = vector_ranking(session, query_vector, CANDIDATES)
    by_text = full_text_ranking(session, body.query, CANDIDATES)
    fused = rrf([by_vector, by_text])[: body.top_k]

    ids = [chunk_id for chunk_id, _ in fused]
    rows = session.execute(select(Chunk, Document).join(Document).where(Chunk.id.in_(ids)))
    found = {chunk.id: (chunk, document) for chunk, document in rows}
    vector_rank = {chunk_id: rank for rank, chunk_id in enumerate(by_vector, start=1)}
    text_rank = {chunk_id: rank for rank, chunk_id in enumerate(by_text, start=1)}

    results = []
    for chunk_id, score in fused:
        chunk, document = found[chunk_id]
        results.append(
            SearchResult(
                chunk_id=chunk.id,
                document_id=document.id,
                doc_type=document.doc_type,
                title=document.title,
                section_path=chunk.section_path,
                context=chunk.context,
                page=chunk.page,
                text=chunk.text,
                score=score,
                vector_rank=vector_rank.get(chunk_id),
                text_rank=text_rank.get(chunk_id),
            )
        )
    return SearchOut(results=results)
