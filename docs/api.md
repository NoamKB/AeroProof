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

**document** = `{id, title, doc_type, language, status, error_code, created_at}`. Never `s3_key` or `sha256`.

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
work twice; this stays harmless as long as ingestion replaces a document's chunks instead of appending (M3). A reset
document has one live job: failed messages sit in the DLQ, which is never re-driven automatically.
