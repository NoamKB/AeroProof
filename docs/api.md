# AeroProof — API contract (compliance-api)

The endpoints the frontend and ai-worker rely on. Agreed with the owner in M2 (2026-12-09); later milestones
add rows. FastAPI also serves the generated schema at `/docs`.

## Conventions
- **Auth.** Both callers send `Authorization: Bearer <token>`. Public endpoints accept only the reviewer's JWT
  (HS256, 12 h, no refresh token). `/internal/*` accepts only the service token (a shared secret in config).
  A missing, invalid, expired or wrong-kind token → `401 not_authenticated`. No 403: there is one role.
  Open without a token: `POST /auth/login`, `GET /health`.
- **Errors.** Every non-2xx response: `{"error": {"code", "message", "request_id", "details"?}}`. `details` is an
  optional object for data the client needs (e.g. the existing document's ID on a duplicate upload).
- **IDs** are integers. Times are ISO 8601 with time zone.

## Endpoints
| # | Method | Path | Caller | Request | Success | Errors (`error.code`) |
|---|---|---|---|---|---|---|
| 1 | POST | `/auth/login` | open | JSON `{username, password}` | 200 `{access_token, token_type: "bearer", expires_in}` | 401 `invalid_credentials`, 422 `validation_error` |
| 2 | POST | `/requirements/import` | reviewer | multipart `file` (.csv / .xlsx), headers `ref`, `topic`, `text` | 200 `{total, created, skipped}` | 401, 415 `unsupported_file_type`, 422 `invalid_file` |
| 3 | GET | `/requirements` | reviewer | — | 200 `[{id, ref, topic, text, language}]` | 401 |
| 4 | POST | `/documents` | reviewer | multipart `file` (.pdf / .docx, ≤ 20 MB), `doc_type`, `title`? (default: file name) | 202 document | 401, 409 `duplicate_document` (`details.document_id`), 413 `file_too_large`, 415 `unsupported_file_type`, 422 `validation_error`, 503 `service_unavailable` |
| 5 | GET | `/documents` | reviewer | — | 200 `[document]` | 401 |
| 6 | GET | `/documents/{id}` | reviewer | — | 200 document | 401, 404 `document_not_found` |
| 7 | GET | `/internal/documents/{id}/download-url` | worker | — | 200 `{url, expires_in}` (presigned S3 GET, 15 min) | 401, 404 |
| 8 | PUT | `/internal/documents/{id}/status` | worker | JSON `{status: processing \| ready \| failed, error_code?}` | 200 document, with the status now stored | 401, 404, 409 `invalid_status_transition`, 422 |
| 9 | PUT | `/internal/documents/{id}/chunks` | worker | JSON `{chunks: [{seq, section_path, paths, context, page?, text}]}`, at least one | 200 `{document_id, status, stored}` | 401, 404, 422, 503 `embeddings_unavailable` |
| 10 | POST | `/internal/search` | worker | JSON `{query, top_k?}` (`top_k` 1–20, default 8) | 200 `{results: [search result]}`, best first | 401, 422, 503 `embeddings_unavailable` |
| 11 | GET | `/internal/chunks/{id}/section` | worker | — | 200 section | 401, 404 `chunk_not_found` |
| 12 | GET | `/internal/sections/resolve` | worker | query `ref` (1–200 characters), `from`? (the chunk id the reference was read in) | 200 section, or `{found: false, reason}` | 401, 422 |

**document** = `{id, title, doc_type, language, status, error_code, created_at}`. Never `s3_key` or `sha256`.
**search result** = `{chunk_id, document_id, doc_type, title, section_path, context, page, text, score, vector_rank, text_rank}`; a citation is `doc_type` + `section_path` (e.g. `OM-A 8.3.b`); `vector_rank` / `text_rank` are null when the chunk was not in that ranking.
**section** = `{found, reason, document_id, doc_type, title, section_path, context, truncated, chunks: [{chunk_id, section_path, page, text}]}`.

## Rules behind the endpoints
**Requirement import (#2).** All rows are checked first; any invalid row (missing value, a `ref` repeated in the
file) → 422 listing the row numbers, and nothing is imported. A `ref` already in the database is skipped, never
updated (decisions D5). Language is detected from the text: any Hebrew letter → `he`, else `en`.

**Upload (#4).** In order: sha256 of the file → insert the row and `flush` (the unique sha256 catches a duplicate,
even two uploads at once; the row gets its ID) → put the file in S3 → commit → send the ingest job to SQS.
- S3 fails → roll back, 503.
- SQS fails after the commit → the document becomes `failed` (`error_code: enqueue_failed`), 503.
- Same file again: existing document `failed` → the file is stored again, the document reset to `queued`, new job,
  202 with the same ID; otherwise 409.

**Document status (#8).** Only the worker moves a document forward; the API sets `queued` at upload.

```
queued ──► processing ──► ready
   │            │
   └────────────┴────────► failed        ready and failed are final
```

| Update | Answer | Why |
|---|---|---|
| Allowed step: `queued→processing`, `processing→ready`, `processing→failed`, `queued→failed` | 200, stored | |
| Same status again | 200, unchanged | A redelivered job repeats its report |
| Anything on a `ready` or `failed` document | 200, unchanged (logged) | A stale or duplicate job must not overwrite a final status |
| `queued→ready` | 409 `invalid_status_transition` | The worker always reports `processing` first: this is a bug, and the error makes the job retry and surface it |

The worker compares the returned status with the one it sent: asked `processing`, got `ready` → another copy
already finished; it deletes the message and stops.

**Known limitations (accepted for the MVP).** Two copies of a job can both pass `processing` at once and do the
work twice; this stays harmless because ingestion replaces a document's chunks instead of appending (#9). A reset
document has one live job: failed messages sit in the DLQ, which is never re-driven automatically.

**Chunks (#9, decisions R19).** The worker sends every chunk of a document in one call; `context` is without the
manual (the API prefixes the document's `doc_type`). Only a `processing` document accepts chunks: the status is
checked, the chunks are embedded (no lock held), the document row is locked and the status checked again, then the
old chunks are deleted and the new ones inserted in one transaction. Any other status → 200 with `status` as stored
and nothing changed (a stale or duplicate job); the worker then stops without reporting `ready`. An embedding failure
→ 503, nothing stored, the job is retried.

**Search (#10, decisions A4, A18).** Over every `ready` document. Two rankings of 50 candidates each, vector (cosine
distance) and full-text (`english` configuration, any query word may match), fused by Reciprocal Rank Fusion
(`1 / (60 + rank)` summed over the rankings). Full-text does not translate: a Hebrew query against English text is
in effect vector-only.

**Sections (#11, #12, decisions A19, A20).** #11: the level-1 section around the chunk (`8.3` for a chunk of
`8.3.b`). #12: the section or nested item the reference names (`Part A 8.3.n`, `paragraph 8.1.o`, `section 2.2
above`). Both: whole chunks in document order, at most 12,000 characters around the requested one, `truncated` when
more exists. A reference that leads nowhere is not an error: `found: false` with a `reason` (stale path, manual not
loaded, two ready documents of one manual, range, regulation, not a reference).
