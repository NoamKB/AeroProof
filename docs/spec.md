# ReguAir (formerly AeroProof) — Spec

Checks an air operator's manuals against regulatory requirements and produces an evidence-linked compliance matrix. Decision support, not a regulator: every AI finding cites quoted manual text and is reviewed by a person.

## 1. Business

Air operators keep long manuals (OM-A…D, training, QA) that must satisfy aviation regulations. Compliance managers check this by hand: for each regulation paragraph they find the manual sections that meet it and record them in a **compliance matrix** for the authority. It is slow, it is repeated whenever a manual changes, and it mixes Hebrew regulations with Hebrew/English manuals. **Users:** operators' compliance managers and external auditors who assess operational manuals against regulatory requirements, identify gaps and review the supporting evidence.

## 2. Solution and scope

The user describes what to check in plain language. An AI planning step proposes the relevant requirements, and the user edits and approves the list. An **assessment agent** then splits each requirement into obligations, searches all manuals for evidence, follows references between sections and manuals, and returns a status with verified quotes and a suggested fix. The user reviews every finding and exports the matrix.

| In scope (MVP) | Out of scope |
|---|---|
| Requirement import (XLSX/CSV), manual upload (PDF/DOCX, text-based), async ingestion | OCR of scanned PDFs, editing manuals |
| AI plan → editable checklist → approval | Autonomous compliance decisions |
| Agentic assessment, 4 statuses, verified quotes | Multiple roles or organizations, MCP |
| Matrix, evidence view, review (accept / change / reject), XLSX export | Regulatory change monitoring (future work) |
| Hebrew + English content (English UI, each Hebrew block right to left), login | |
| **Below the cut line, in order:** ① amendment drafting for gaps ② re-check of findings after a manual revision ③ reviewer search screen | |

**Statuses** (per requirement, derived from its obligations): **Covered**: every obligation has evidence · **Partial**: some do · **Possibly non-compliant**: a quote contradicts an obligation (e.g., a 20-min reserve where 30 is required) · **No evidence found**: nothing found within the search budget. The last one does not claim a gap. The reviewer decides.

## 3. User flow

```mermaid
sequenceDiagram
  actor U as Compliance manager
  participant API as compliance-api
  participant Q as SQS
  participant W as ai-worker
  U->>API: Upload requirements + manuals
  API->>Q: ingest job → W parses + chunks → API embeds + indexes
  U->>API: "Check crew training, recurrency and records"
  API->>Q: plan job → W returns proposed requirements + reasons
  U->>API: Edit checklist, approve
  API->>Q: one assess job per requirement
  W->>API: search / read_section / follow_reference (loop) → finding
  U->>API: Matrix → finding → evidence → accept / change / reject → export XLSX
```
The user works only with compliance-api through the UI. Every slow step (ingestion, planning, assessment) goes through the SQS queue to ai-worker, so the user is never kept waiting on an LLM. The worker reports results back to compliance-api, and the UI shows progress as they arrive. The two human checkpoints are approving the plan and reviewing each finding.

## 4. Service architecture

```mermaid
flowchart LR
  UI[frontend<br/>Next.js] -->|REST + JWT| API[compliance-api<br/>FastAPI]
  API --> DB[(PostgreSQL + pgvector)]
  API --> S3[(S3 documents)]
  API -->|enqueue| Q[SQS jobs] --> W[ai-worker<br/>LangGraph]
  Q -.->|3 failed receives| DLQ[SQS DLQ]
  W -->|HTTP tools, service token| API
  W --> LLM[Claude API]
  API --> EMB[OpenAI embeddings]
  W --> LF[Langfuse]
```
The frontend calls only compliance-api, which stores data and queues jobs. ai-worker consumes jobs, calls Claude, and calls compliance-api back over HTTP for retrieval and to save results. A job that fails 3 times moves to the DLQ (dead-letter queue).

| Service | Responsibility | Owns |
|---|---|---|
| frontend | Workspace UI: documents, plan checklist, matrix, evidence, review. English UI, Hebrew content right to left. Keeps the reviewer's JWT in an httpOnly, `Secure` cookie and forwards `/api/*` to compliance-api, never `/internal/*` (decisions R22); answers only requests that came through our CloudFront distribution (R23) | nothing |
| compliance-api | Auth, requirements, documents, runs, findings, review, export. **Retrieval module** (hybrid search, the only component that calls the embedding model) | DB, S3 bucket, SQS producer |
| ai-worker | Stateless SQS consumer: document parsing and chunking, planning call, assessment agent | nothing; reads and writes only through compliance-api |

**AI proposes, the API decides.** The worker has no DB or S3 credentials (files come via presigned URLs); in the MVP this is enforced by code and configuration, not IAM, because both containers share the EC2 role (accepted limitation, decisions R11). Its endpoints: `GET /internal/documents/{id}/download-url`, `PUT /internal/documents/{id}/status`, `PUT /internal/documents/{id}/chunks`, `POST /internal/search`, `GET /internal/chunks/{id}/section`, `GET /internal/sections/resolve?ref=&from=`, `PUT /internal/runs/{id}/plan`, `POST /internal/run-items/{id}/finding`, `POST /internal/run-items/{id}/failure`. Full contract: `docs/api.md`.

## 5. AI pipeline: ingestion → planning → assessment

Three stages, each an ai-worker job taken from the SQS queue. The LLM proposes; compliance-api verifies quotes and computes each status; a person approves the plan and reviews every finding (§3).

**① Ingestion: make manuals searchable.** Parse PDF/DOCX (rebuilding Word's automatic numbering, which is not in the paragraph text) → split by section structure (one chunk per item such as `OM-A 8.3.b`, decisions A17), keeping the full section path (e.g., `OM-A 8.3.n`) and, for PDFs, the page per chunk → the API embeds the chunks (OpenAI `text-embedding-3-large`, 1536 dims) and indexes them for vector and keyword search.

**② Planning: what to check (one LLM call, not an agent).** Input: the request + the requirement library (~40 items). Output: `[{requirement_id, include, reason}]`, biased toward inclusion, plus nearest excluded items. It pre-fills the checklist the user edits and approves (or picks by hand).

**③ Assessment: is each requirement met? (LangGraph agent, Agentic RAG, one job each).** The agent splits the requirement into **obligations**, the separate duties it contains (e.g., "hold a 30-min fuel reserve" and "record it"). It then chooses each next step from what it has found so far. Its state holds the requirement, the obligations, the investigation history (every tool call and result, so the evidence and the queries tried) and the tool-call count; every obligation is labeled once, at the end, from the whole history (decisions A21). Three tools:

| Tool | Returns | Used to |
|---|---|---|
| `search(query)` | Top chunks from hybrid search over all manuals (pgvector + Postgres full-text, `english` config, any word may match; merged by Reciprocal Rank Fusion). Full-text does not translate: the agent searches in the manuals' language (decisions A18) | Find evidence, in Hebrew or English |
| `read_section(chunk_id)` | The full section around a chunk | Check conditions and exceptions before labeling a contradiction |
| `follow_reference(ref)` | The section or nested item an explicit reference points to (`Part A 8.3.n`, `OM-B 2.1`), in the same or another manual, or not found | Follow cross-references instead of guessing a search |

```
decompose → obligations[]
loop (≤10 tool calls):
   review state → next action: search | read_section | follow_reference | finish
   label obligations: covered | contradicted | not_found (+ quotes, chunk_ids)
finalize → rationale + suggested fix → POST finding · compliance-api: verify quotes → derive status → save
```

**Guardrails: limits on what the AI can get wrong.**
- **Fixed requirement library:** requirements are imported (FR-2) as fixed, identifiable records, not interpreted from regulation text. The AI selects, decomposes and assesses them but never defines them: less room to miss, invent or alter one; traceable and auditable, not deterministic. The library is data, not code; completeness depends on it and the approved checklist.
- **Quote verification (compliance-api):** each quote must appear in its cited chunk after whitespace normalization. A quote that fails is dropped and its obligation becomes `not_found`.
- **Status is computed by compliance-api, not the LLM:** any contradicted → Possibly non-compliant; all covered → Covered; none covered → No evidence found; otherwise Partial.
- **Bounded execution:** at most 10 tool calls per requirement; obligations still unlabeled at the limit become `not_found`. Search behavior is guided by the prompt, not by extra code rules; it is refined from what Langfuse traces show.

**Models and prompts.** The chat LLM is configurable (default `claude-opus-5-5`; optional model comparison after the MVP). Prompts are versioned files in Git; the version is stored on each finding. Langfuse traces every LLM and tool call with `run_id`, `requirement_id` and `prompt_version`.

**Rejected alternatives:** the old prototype (single-shot RAG with a 1–10 score; a score isn't actionable). Single-shot RAG stays only as an evaluation baseline (§9), so choosing an agent is measured, not assumed · second agent for regulatory change monitoring (future work) · agentic planner (call + editable checklist is simpler) · sync AI, no queue (runs take minutes; no retry) · retrieval service (no separate scaling need).

## 6. Requirements

| ID | Functional requirement |
|---|---|
| FR-1 | Login (single reviewer role). User endpoints require a JWT, `/internal/*` the service token; only login and `/health` are open |
| FR-2 | Import requirements from XLSX/CSV (reference, topic, text; Hebrew or English) |
| FR-3 | Upload manuals (PDF/DOCX ≤ 20 MB). Returns 202. Status `queued → processing → ready / failed` |
| FR-4 | Create a run from a plain-language request. Planner proposes requirements with reasons; the user edits and approves |
| FR-5 | Approved run assesses each requirement asynchronously, with live progress |
| FR-6 | Matrix: requirement, status, manual references, AI vs reviewed, filter by status |
| FR-7 | Finding detail: obligations, verified quotes linked to the full section text, rationale, suggested fix |
| FR-8 | Review: accept, change status with a note, or reject. Every review action is logged (who, before, after, when) |
| FR-9 | Export the matrix to XLSX, including review state |

| Area | Non-functional requirement |
|---|---|
| Reliability | The UI never waits on an LLM. Jobs are idempotent (finding upserted per run item), so redelivery creates no duplicate |
| Traceability | Each finding stores model, prompt version, chunk IDs and Langfuse trace ID |
| Errors | Every non-2xx returns `{error: {code, message, request_id}}`, plus an optional `details` object when the client needs data (e.g. the existing document ID) |
| Security | HTTPS through CloudFront at `https://reguair.com` (R24); the server reachable only from our distribution (security group + secret origin header). The CloudFront → EC2 leg is plain HTTP inside AWS; the owner accepts sign-in and the real manuals through the public domain (R23, R24). Private S3, IAM instance role (no AWS keys on the box), GitHub → AWS through OIDC (no stored keys), service token between services, secrets in SSM Parameter Store, written to the instance at deploy |
| Cost | Tool-call cap per requirement, provider budget limits, login before any token spend. Estimate ≈ $5 per 15-requirement run on Opus 5.5 |

**Failure behavior**

| Situation | Behavior |
|---|---|
| Job error or timeout (ingest, plan, assess) | SQS retries. On the 3rd receive the worker reports the failure to compliance-api, then the message goes to the DLQ (alarm). Ingest → document `failed`. Plan → empty checklist, the user picks by hand. Assess → item `failed`, run completes with "n failed", item retryable from the UI |
| Model output fails schema | One repair attempt, then failed without retry, as above (`invalid_model_output`) |
| PDF has no extractable text (scanned) | Document `failed: no_extractable_text` |
| DOCX without a numbered Word outline (typed section numbers) | Document `failed: no_numbered_outline` (decisions D7) |
| Same file uploaded twice | sha256 match → 409 with the existing document ID; if that document `failed`, it is re-queued instead (202, same ID) |

## 7. Data model

```mermaid
erDiagram
  DOCUMENT ||--o{ CHUNK : contains
  RUN ||--o{ RUN_ITEM : selects
  REQUIREMENT ||--o{ RUN_ITEM : assessed_in
  RUN_ITEM ||--o| FINDING : produces
  FINDING ||--o{ EVIDENCE : cites
  CHUNK ||--o{ EVIDENCE : quoted_in
  FINDING ||--o{ REVIEW_EVENT : logs
```

| Entity | Key fields |
|---|---|
| REQUIREMENT | id, ref (e.g., chapter/section), topic, text, language |
| DOCUMENT | id, title, doc_type (OM-A, OM-D, QA…), language, s3_key, sha256, status |
| CHUNK | id, document_id, seq, section_path, paths (every path inside it), context (manual > chapter > section), page (PDF only; null for DOCX), text, embedding `vector(1536)`, tsv |
| RUN | id, request_text, status (`planning / plan_ready / running / completed`), error_code (planning failed), created_by |
| RUN_ITEM | id, run_id, requirement_id, included, planner_reason, job_status (`pending / queued / done / failed`), error_code, attempts |
| FINDING | id, run_item_id (unique), ai_status, obligations jsonb (labels, quotes, queries tried), rationale, suggested_fix, model, prompt_version, trace_id, review_status (`pending / accepted / changed / rejected`), final_status, note |
| EVIDENCE / REVIEW_EVENT | finding_id, chunk_id, obligation_idx, quote / finding_id, actor, before, after, at |

## 8. Cloud architecture (AWS)

```mermaid
flowchart LR
  U[Browser] -->|HTTPS| CF[CloudFront] -->|HTTP + origin header| EC2
  OP[Operator] -->|SSM tunnel| EC2
  GH[GitHub Actions] -->|images| ECR[(ECR)] --> EC2
  GH -->|OIDC role · deploy via SSM| EC2
  subgraph AWS
    EC2[EC2 · Docker Compose · IAM role<br/>frontend · compliance-api · ai-worker]
    EC2 --> RDS[(RDS PostgreSQL<br/>+ pgvector)]
    EC2 --> S3[(S3)]
    EC2 --> SQS[SQS + DLQ]
    EC2 -.-> CW[CloudWatch<br/>logs + DLQ alarm]
  end
  EC2 --> EXT[Claude API · OpenAI · Langfuse]
```

One EC2 instance in `eu-north-1` runs the three containers. Its IAM role grants S3 and SQS access, so no AWS keys are stored on it (the containers share it: decisions R11). All state is in RDS and S3, so EC2 can be rebuilt from the ECR images. CloudWatch alarms (state only, no notification) when a job lands in the DLQ. Browsers reach the frontend over HTTPS through CloudFront at `reguair.com` (R24); the security group admits only CloudFront, and the frontend answers only requests that carry the distribution's secret origin header; it proxies `/api/*` to compliance-api. A second frontend on the server's loopback serves the SSM tunnel (decisions R23). **CI** (every PR): lint, unit and API tests, frontend build. **CD** (merge to `main`): an OIDC role (no stored keys) builds → ECR → starts EC2 if stopped → deploys over SSM Run Command (no SSH) → checks every service reports the new commit, the origin check, a ping job through the queue and signed-in reads → a public smoke test through CloudFront (`infra/smoke.sh`; decisions R12, R13, R23). Local dev and CI use PostgreSQL + pgvector in Docker.

## 9. Test plan

| Level | What | How |
|---|---|---|
| Unit | Section-aware chunker (HE/EN), reference resolution, status derivation, quote verification, rank fusion, requirement import | pytest, table-driven |
| API | Endpoints, auth, review transitions, structured errors, idempotent finding upsert | TestClient + Postgres container; S3/SQS via moto; fake embedding vectors |
| Worker | Agent loop bound, follow-reference, not-found, contradiction and schema-repair paths | Scripted fake chat model, no network |
| AI eval (manual, not a CI gate) | **Planning:** recall on ~10 requests. **Assessment:** three configurations on the same dataset: ① Simple RAG baseline (one search + one LLM call; same model, retrieval, output schema and quote verification) ② agent + prompt V1 ③ agent + prompt V2, written from failures seen in V1 traces. Model, tools, retrieval and tool budget stay fixed. Metrics: status accuracy, evidence completeness (expected sections cited), quote-verification rate, latency and cost per requirement | One eval script; Langfuse datasets, scores and traces; results recorded in the repo |

**Data.** *Development, validation and demo:* real aviation manuals of an operator and regulations, authorized for educational purposes, including processing by OpenAI, Anthropic, Langfuse Cloud and AWS. Not committed to the repository, and nothing in it (fixtures, results, quotes) may show the operator's name, logo or manual text; the demo uses the original manuals (decisions D1). *Evaluation:* synthetic or controlled datasets with predefined expected outcomes (ground truth): about 40 requirements across 5 topics, and manuals with planted covered, partial, contradicted and missing cases. Each obligation lists its expected manual sections, and each case is tagged (single section, spread across manuals, cross-reference, condition or exception) so results can be read per type. Expected outcomes are fixed when a dataset is written and checked by the owner, never taken from system output. The eval sets are a **repeatable baseline**: every change to chunking, retrieval, prompts, agent logic or the LLM is measured against them before it is kept.
