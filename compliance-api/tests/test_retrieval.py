"""Retrieval module: chunk storage, hybrid search with RRF, sections and reference resolution.

Postgres container + moto + fake embeddings (word hashing: texts sharing words are close).
"""

import itertools

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.db import get_engine
from app.errors import ApiError
from app.main import app
from app.models import Chunk, Document
from app.retrieval import sections
from app.retrieval.embeddings import FakeEmbedder, get_embedder
from app.retrieval.search import rrf

FILE_NUMBER = itertools.count()


def chunk(seq, section_path, body, paths=None, context="8 Operating Procedures"):
    return {
        "seq": seq,
        "section_path": section_path,
        "paths": paths or [section_path],
        "context": context,
        "page": None,
        "text": body,
    }


def upload(api, doc_type: str) -> int:
    content = f"%PDF-1.7 synthetic {doc_type} {next(FILE_NUMBER)}".encode()
    response = api.post(
        "/documents", files={"file": ("m.pdf", content)}, data={"doc_type": doc_type}
    )
    return response.json()["id"]


def set_status(api, document_id, status):
    body = {"status": status, "error_code": "test" if status == "failed" else None}
    return api.put(f"/internal/documents/{document_id}/status", json=body)


def put_chunks(api, document_id, chunks):
    return api.put(f"/internal/documents/{document_id}/chunks", json={"chunks": chunks})


@pytest.fixture
def ingest(worker_api):
    """Upload → processing → chunks → ready, as the ingest job does. Returns the document id."""

    def ingest(doc_type: str, chunks: list[dict], ready: bool = True) -> int:
        document_id = upload(worker_api, doc_type)
        set_status(worker_api, document_id, "processing")
        assert put_chunks(worker_api, document_id, chunks).status_code == 200
        if ready:
            set_status(worker_api, document_id, "ready")
        return document_id

    return ingest


OM_A = [
    chunk(0, "8.3", "8.3 Flight Procedures\nThis section applies to every flight."),
    chunk(1, "8.3.a", "a. Fuel policy: the commander checks the final reserve fuel."),
    chunk(
        2,
        "8.3.b",
        "b. Night vision goggles (NVG) are used only by trained crews.\nii. Recurrent training.",
        paths=["8.3.b", "8.3.b.i", "8.3.b.ii"],
    ),
    chunk(3, "8.4.a", "a. Low visibility take-off requires an approved runway."),
]


# --- PUT chunks ------------------------------------------------------------------------------


def test_chunks_are_stored_with_manual_context_embedding_and_tsv(ingest, db_session):
    document_id = ingest("OM-A", OM_A)

    stored = db_session.scalars(select(Chunk).order_by(Chunk.seq)).all()
    assert [(c.seq, c.section_path, c.document_id) for c in stored] == [
        (0, "8.3", document_id),
        (1, "8.3.a", document_id),
        (2, "8.3.b", document_id),
        (3, "8.4.a", document_id),
    ]
    assert stored[2].paths == ["8.3.b", "8.3.b.i", "8.3.b.ii"]
    assert stored[0].context == "OM-A > 8 Operating Procedures"  # the API adds the manual
    assert len(stored[0].embedding) == 1536
    # tsv: the english configuration stems ("goggles" → "goggl") and drops stop words
    tsv = db_session.scalar(text("SELECT tsv::text FROM chunks WHERE seq = 2"))
    assert "'goggl'" in tsv and "'nvg'" in tsv and "'are'" not in tsv


def test_chunks_of_a_second_delivery_replace_the_first(worker_api, db_session):
    document_id = upload(worker_api, "OM-A")
    set_status(worker_api, document_id, "processing")
    put_chunks(worker_api, document_id, OM_A)

    response = put_chunks(worker_api, document_id, OM_A[:2])  # a duplicate job, re-chunked

    assert response.json() == {"document_id": document_id, "status": "processing", "stored": 2}
    assert db_session.scalar(select(text("count(*)")).select_from(Chunk)) == 2


@pytest.mark.parametrize("status", ["queued", "ready", "failed"])
def test_only_a_processing_document_accepts_chunks(worker_api, db_session, status):
    document_id = upload(worker_api, "OM-A")
    if status != "queued":
        set_status(worker_api, document_id, "processing")
        set_status(worker_api, document_id, status)

    response = put_chunks(worker_api, document_id, OM_A)

    assert response.status_code == 200  # a stale job stops quietly (decisions R17)
    assert response.json() == {"document_id": document_id, "status": status, "stored": 0}
    assert db_session.scalars(select(Chunk)).all() == []


def test_status_is_checked_again_after_the_slow_embedding(worker_api, db_session):
    # Another copy of the job finishes (ready) while this one is embedding: under the lock,
    # this one sees `ready` and must not replace the chunks of a final document
    document_id = upload(worker_api, "OM-A")
    set_status(worker_api, document_id, "processing")

    class FinishesMeanwhile(FakeEmbedder):
        def embed(self, texts):
            with Session(get_engine()) as other:
                other.get(Document, document_id).status = "ready"
                other.commit()
            return super().embed(texts)

    app.dependency_overrides[get_embedder] = FinishesMeanwhile

    response = put_chunks(worker_api, document_id, OM_A)

    assert response.json() == {"document_id": document_id, "status": "ready", "stored": 0}
    assert db_session.scalars(select(Chunk)).all() == []


def test_an_embedding_failure_stores_nothing(worker_api, db_session):
    document_id = upload(worker_api, "OM-A")
    set_status(worker_api, document_id, "processing")

    class Down:
        def embed(self, texts):
            raise ApiError(503, "embeddings_unavailable", "The embedding service failed")

    app.dependency_overrides[get_embedder] = Down

    response = put_chunks(worker_api, document_id, OM_A)

    assert response.status_code == 503  # the worker's job is retried (R15)
    assert response.json()["error"]["code"] == "embeddings_unavailable"
    assert db_session.scalars(select(Chunk)).all() == []


def test_chunks_for_an_unknown_document_is_404(worker_api):
    assert put_chunks(worker_api, 999, OM_A).status_code == 404


# --- RRF and search -------------------------------------------------------------------------


@pytest.mark.parametrize(
    "rankings, expected_order",
    [
        ([[1, 2, 3], [3, 4]], [3, 1, 2, 4]),  # in both lists beats first in one list only
        ([[1, 2], [2, 1]], [1, 2]),  # equal scores: lower chunk id first (deterministic)
        ([[5], []], [5]),  # one list empty (e.g. no full-text hit)
        ([[], []], []),
    ],
)
def test_rrf_order(rankings, expected_order):
    assert [chunk_id for chunk_id, _ in rrf(rankings)] == expected_order


def test_rrf_score_is_the_sum_of_reciprocal_ranks():
    [(chunk_id, score)] = rrf([[7], [7]], k=60)

    assert (chunk_id, score) == (7, pytest.approx(2 / 61))


def search(api, query, top_k=8):
    response = api.post("/internal/search", json={"query": query, "top_k": top_k})
    assert response.status_code == 200
    return response.json()["results"]


def test_search_returns_citable_results_with_both_ranks(worker_api, ingest):
    document_id = ingest("OM-A", OM_A)

    results = search(worker_api, "NVG night vision goggles training")

    top = results[0]
    assert (top["doc_type"], top["section_path"], top["document_id"]) == (
        "OM-A",
        "8.3.b",
        document_id,
    )
    assert top["vector_rank"] == 1 and top["text_rank"] == 1
    assert top["context"] == "OM-A > 8 Operating Procedures"
    assert top["text"].startswith("b. Night vision goggles")


def test_an_exact_term_is_found_by_full_text_whatever_the_vector_says(worker_api, ingest):
    ingest("OM-A", OM_A)

    results = search(worker_api, "NVG")

    assert results[0]["section_path"] == "8.3.b"
    assert results[0]["text_rank"] == 1
    others = [r for r in results if r["section_path"] != "8.3.b"]
    assert all(r["text_rank"] is None for r in others)  # no other chunk has the word


def test_full_text_matches_any_word_and_stems(worker_api, ingest):
    ingest("OM-A", OM_A)

    # "reserves" → "reserv" matches "reserve"; "submarine" matches nothing: OR still finds it
    results = search(worker_api, "reserves submarine")

    assert results[0]["section_path"] == "8.3.a"
    assert results[0]["text_rank"] == 1


def test_a_query_of_stop_words_only_has_no_full_text_hits(worker_api, ingest):
    ingest("OM-A", OM_A)

    results = search(worker_api, "the and of")

    assert results  # the vector ranking still answers
    assert all(r["text_rank"] is None for r in results)


def test_full_text_does_not_cross_languages(worker_api, ingest):
    # Hebrew query, English manual: no full-text hit (decisions A18); Hebrew text itself is
    # indexed, so a Hebrew query does match a Hebrew chunk
    ingest("OM-A", OM_A)
    ingest("OM-C", [chunk(0, "2.1.a", "א. על הצוות לבדוק את כמות הדלק לפני ההמראה.")])

    results = search(worker_api, "כמות הדלק")

    by_text = [r for r in results if r["text_rank"] is not None]
    assert [(r["doc_type"], r["section_path"]) for r in by_text] == [("OM-C", "2.1.a")]


def test_only_ready_documents_are_searched(worker_api, ingest):
    ingest("OM-A", OM_A)
    ingest("OM-D", [chunk(0, "3.8.a", "a. NVG procedures still being ingested.")], ready=False)

    results = search(worker_api, "NVG")

    assert {r["doc_type"] for r in results} == {"OM-A"}


def test_top_k_limits_the_results(worker_api, ingest):
    ingest("OM-A", OM_A)

    assert len(search(worker_api, "fuel", top_k=2)) == 2


# --- read_section ------------------------------------------------------------------------------


def chunk_id(db_session, section_path):
    return db_session.scalar(select(Chunk.id).where(Chunk.section_path == section_path))


def test_read_section_returns_the_whole_level_1_section_in_order(worker_api, ingest, db_session):
    ingest("OM-A", OM_A)

    response = worker_api.get(f"/internal/chunks/{chunk_id(db_session, '8.3.b')}/section")

    body = response.json()
    assert (body["doc_type"], body["section_path"], body["truncated"]) == ("OM-A", "8.3", False)
    # each chunk keeps its id: a quote is cited as, and verified against, that chunk
    assert [c["section_path"] for c in body["chunks"]] == ["8.3", "8.3.a", "8.3.b"]
    assert all(c["chunk_id"] for c in body["chunks"])


def test_read_section_is_capped_around_the_chunk(worker_api, ingest, db_session, monkeypatch):
    long = [chunk(n, f"8.3.{letter}", f"{letter}. " + "x" * 98) for n, letter in enumerate("abcde")]
    ingest("OM-A", long)
    monkeypatch.setattr(sections, "SECTION_MAX_CHARS", 320)  # room for 3 chunks of 101

    body = worker_api.get(f"/internal/chunks/{chunk_id(db_session, '8.3.c')}/section").json()

    assert [c["section_path"] for c in body["chunks"]] == ["8.3.b", "8.3.c", "8.3.d"]
    assert body["truncated"] is True


def test_read_section_of_an_unknown_chunk_is_404(worker_api):
    response = worker_api.get("/internal/chunks/999/section")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "chunk_not_found"


# --- resolve -----------------------------------------------------------------------------------


def resolve(api, ref, from_chunk=None):
    params = {"ref": ref} | ({"from": from_chunk} if from_chunk else {})
    response = api.get("/internal/sections/resolve", params=params)
    assert response.status_code == 200  # never an error for a reference (review focus #4)
    return response.json()


@pytest.fixture
def two_manuals(ingest, db_session):
    ingest("OM-A", OM_A)
    om_d = [
        chunk(0, "3.8", "3.8 Records", context="3 Training"),
        chunk(1, "3.8.a", "a. Keep training records.", context="3 Training"),
    ]
    ingest("OM-D", om_d)
    return chunk_id(db_session, "3.8.a")  # a chunk in OM-D, to resolve from


@pytest.mark.parametrize(
    "ref, section_path, chunk_paths",
    [
        ("Part A 8.3.b", "8.3.b", ["8.3.b"]),
        ("OMA article 8.3.b.ii", "8.3.b.ii", ["8.3.b"]),  # nested item inside chunk 8.3.b
        ("Part A chapter 8.3", "8.3", ["8.3", "8.3.a", "8.3.b"]),  # a section: all its chunks
        ("om-a 8.4.a", "8.4.a", ["8.4.a"]),
    ],
)
def test_resolve_to_another_manual(worker_api, two_manuals, ref, section_path, chunk_paths):
    body = resolve(worker_api, ref, from_chunk=two_manuals)

    assert body["found"] is True
    assert (body["doc_type"], body["section_path"]) == ("OM-A", section_path)
    assert [c["section_path"] for c in body["chunks"]] == chunk_paths


def test_a_reference_without_a_manual_resolves_in_the_manual_it_was_read_in(
    worker_api, two_manuals
):
    body = resolve(worker_api, "section 3.8 above", from_chunk=two_manuals)

    assert (body["found"], body["doc_type"], body["section_path"]) == (True, "OM-D", "3.8")


@pytest.mark.parametrize(
    "ref, from_chunk, reason_part",
    [
        ("Part A 8.7.2", True, "does not exist"),  # stale reference (M0: four of them)
        ("Part A 8.3.c", True, "does not exist"),  # an item that is not there
        ("Part B 2.1", True, "not loaded"),
        ("section 3.8", False, "no manual named"),
        ("(0/+2/+4/+6)", True, "not a reference"),
    ],
)
def test_references_that_lead_nowhere_are_not_found(
    worker_api, two_manuals, ref, from_chunk, reason_part
):
    body = resolve(worker_api, ref, from_chunk=two_manuals if from_chunk else None)

    assert body["found"] is False
    assert reason_part in body["reason"]
    assert body["chunks"] == []


@pytest.mark.parametrize(
    "ref, found, section_path",
    [
        ("Part D 3.9.a.ix.B", True, "3.9.a.ix.(B)"),  # written without the parentheses (A20)
        ("Part D 3.9.a.ix.(B)", True, "3.9.a.ix.(B)"),  # as numbered: unchanged
        ("Part D 3.9.a.ix.C", False, None),  # exists in no form: still not found
    ],
)
def test_a_label_written_without_its_parentheses_resolves(
    worker_api, ingest, ref, found, section_path
):
    nested = ["3.9.a", "3.9.a.ix", "3.9.a.ix.(A)", "3.9.a.ix.(B)"]
    ingest("OM-D", [chunk(0, "3.9.a", "a. Checks.\nix. Items.\n(B) Second item.", paths=nested)])

    body = resolve(worker_api, ref)

    assert (body["found"], body["section_path"]) == (found, section_path)


def test_two_ready_documents_of_one_manual_are_ambiguous(worker_api, ingest):
    # One version of each manual (decisions A20): never pick one silently
    ingest("OM-A", OM_A)
    ingest("OM-A", OM_A[:1])

    body = resolve(worker_api, "Part A 8.3")

    assert body["found"] is False
    assert "ambiguous" in body["reason"]
