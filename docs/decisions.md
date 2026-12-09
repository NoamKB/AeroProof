# Decision Record — AeroProof

Working record for `docs/spec.md`. **Agreed** = settled with the owner. **Proposed** = Claude's default, open to correction.

## Product
| # | Decision | Status |
|---|---|---|
| P1 | Output is a compliance matrix (requirement → manual reference → status → quoted evidence), not a 1–10 score | Agreed |
| P2 | Four statuses: Covered / Partial / Possibly non-compliant / No evidence found. Defined per obligation (see A2) | Agreed |
| P3 | Decision support only: every AI finding is reviewed (accept / change status + note / reject); AI vs human-reviewed shown distinctly | Agreed |
| P4 | Users: operators' compliance managers and external auditors, served by a single reviewer role. Basic login (public server + paid LLM calls) | Proposed |
| P5 | Hebrew + English documents; UI supports RTL | Agreed |
| P6 | Export matrix to XLSX | Proposed |

## Scope
| # | Decision | Status |
|---|---|---|
| S1 | MVP: upload requirements (XLSX/CSV) · upload manuals (PDF/DOCX) → async ingestion · plan → approve → assess · matrix + finding detail with linked evidence · review · export · login | Agreed |
| S2 | Below the cut line, in order: ① amendment drafting ② re-check after a manual revision (stale findings) ③ reviewer search screen | Agreed |
| S3 | Out: MCP, multi-role/multi-tenant, OCR of scanned PDFs, editing manuals, regulatory change monitoring (future work; no second agent, see [Rationale → A2](#a2--deepen-the-assessment-agent-instead-of-adding-a-second-agent)) | Agreed (updated 2026-12-06) |
| S4 | Build order: repo/CI/CD/AWS + eval datasets → data model, import, ingestion, hybrid search → assessment agent → planning, runs, matrix, review, export → frontend → failure paths, Langfuse, evals → cut-line features. If behind schedule inside the MVP, simplify: CloudWatch alarm → page refresh instead of live progress → CSV instead of XLSX → build images on EC2 instead of ECR. (Moved out of spec.md for the 4-page limit; belongs in the implementation plan) | Proposed |

## Data
| # | Decision | Status |
|---|---|---|
| D1 | Real aviation manuals of an operator, authorized for educational purposes, are used for development, validation and the demo. Never committed to Git. Processing their text by OpenAI, Anthropic, Langfuse Cloud and AWS is authorized (owner, 2026-12-07). No de-identification: the deployed demo, its exports and screenshots use the original manuals (owner, 2026-12-07). Nothing committed to Git may contain the operator's name, logo or verbatim manual text (test fixtures, eval results, quotes in docs); the eval dataset is synthetic (D2). In deployment the manuals are stored in the shared course AWS account, whose administrators can read them: risk accepted by the owner (2026-12-07). The two PDFs (AOC, Ops Specs) are not in the initial corpus: the demo scenario does not need them | Agreed (updated 2026-12-07) |
| D2 | Evaluation uses synthetic or controlled datasets with predefined expected outcomes (ground truth): about 40 requirements across 4–5 topics; manuals with planted covered / partial / contradicted / missing cases. Each obligation lists its expected manual sections (by section path); each case is tagged: single section, spread across manuals, cross-reference, condition or exception | Agreed (updated 2026-12-06) |
| D3 | Separate eval datasets for planning and assessment. Planning: about 10 user requests over the existing expert-written IFR requirement library, each with manually defined expected requirements approved by the owner; metrics recall (priority: a missed requirement is never assessed) and precision (built in M4). Assessment metrics: status accuracy, evidence completeness (expected sections cited by a verified quote), quote-verification rate, latency and cost per requirement. They form a repeatable baseline for every change to chunking, retrieval, prompts, agent logic and LLM selection | Agreed (updated 2026-12-06) |
| D4 | System is data-agnostic: works with any regulation list and manuals, no code change | Agreed |
| D6 | Requirement import file: fixed headers `ref`, `topic`, `text` (any letter case); language detected from the text (any Hebrew letter → `he`, else `en`). Any invalid row (missing value, `ref` repeated in the file) rejects the whole file with the row numbers: nothing is half-imported. The owner adapts the source library's columns once | Agreed (owner, 2026-12-09) |
| D5 | Requirement import (FR-2): a row whose `ref` already exists is skipped, never updated; the import reports how many were created and skipped. Requirements stay fixed records (A11), so past runs keep the meaning they were assessed with | Agreed (owner, 2026-12-08) |

## AI
| # | Decision | Status |
|---|---|---|
| A1 | Planning = one structured LLM call: request + requirement library → selected IDs + reason each; biased to inclusion; shows nearest excluded. Pre-fills an editable checklist; manual selection is the fallback | Agreed |
| A2 | Assessment = the one real agent (LangGraph). It decomposes the requirement into obligations, then chooses each next action from its state (labels, quotes, queries tried): `search`, `read_section`, `follow_reference` or finish. It labels each obligation covered / contradicted / not found with quotes. Deepened instead of adding a second agent: [Rationale → A2](#a2--deepen-the-assessment-agent-instead-of-adding-a-second-agent) | Agreed (updated 2026-12-06) |
| A3 | Loop bounded by a tool-call cap (10 per requirement); obligations unlabeled at the cap → not found. No extra code rules for search strategy or contradiction checks at this stage: the prompt guides them, and they are refined from problems seen in Langfuse traces | Agreed (updated 2026-12-06) |
| A4 | Hybrid retrieval (pgvector + Postgres full-text), always across all manuals in the corpus, merged by Reciprocal Rank Fusion: a chunk that ranks well in either list rises, with no score calibration between the two searches. No separate reranker in the MVP: it adds a call per search with no measured need; revisit only if the eval shows relevant chunks missing from the top results. (`read_section` expands context around a chosen chunk; it does not rerank.) | Agreed (updated 2026-12-07) |
| A5 | Every quote verified in code by compliance-api to exist in its cited chunk before a finding is saved | Agreed |
| A6 | All LLM calls traced in Langfuse | Agreed (course requirement) |
| A7 | Chat LLM: Claude Opus 5.5 (`claude-opus-5-5`) via the Anthropic API, using the owner's $100/month API credits. Model configurable (env setting); OpenAI chat is the fallback if credits run out. No self-hosted models. Optional, time-boxed model comparison only after the MVP works | Agreed |
| A8 | Embeddings: OpenAI `text-embedding-3-large` at 1536 dimensions, chosen independently of the chat model; fixed for the project. **Why: Hebrew support.** One multilingual model puts Hebrew and English text in the same vector space, so a Hebrew requirement can find evidence in an English manual and the reverse. It also covers a gap in keyword search: Postgres full-text has no Hebrew stemmer, and Hebrew attaches prefixes ("and", "the", "in", "to", "from") to the word itself, so exact-word matching misses many relevant passages. Hebrew retrieval quality is an assumption until measured on the eval set (D3) | Agreed |
| A9 | The LLM labels each obligation (covered / contradicted / not found); code in compliance-api derives the finding status deterministically (any contradicted → Possibly non-compliant; all covered → Covered; none covered → No evidence found; else Partial) | Proposed |
| A10 | An unverifiable quote is dropped and its obligation becomes "not found"; the drop is logged in the trace | Proposed |
| A11 | Structured regulatory requirement library: requirements are imported (S1) as predefined, individually identifiable records in PostgreSQL. The AI selects, decomposes and assesses them; it never defines them. Full rationale under [Rationale → A11](#a11--structured-regulatory-requirement-library). Clarifies existing design (S1, D4, A1, A2); no change to architecture or scope | Agreed (2026-12-04) |
| A12 | `follow_reference(ref)`: resolves an explicit reference (`Part A 8.3.n`, `OM-B 2.1`) to a section or nested item in the same or another manual by document type and section path; unresolved → not found, and the agent may search instead. Endpoint `GET /internal/sections/resolve` in the retrieval module (R2) | Agreed (2026-12-06) |
| A13 | Simple RAG baseline as an evaluation mechanism only, not a product feature: one search with the requirement text + one LLM call, same model, retrieval, output schema, quote verification and status derivation as the agent. One eval script runs three configurations on the same dataset: baseline, agent + prompt V1, agent + prompt V2. Results in Langfuse (datasets, scores, traces) and recorded in the repo | Agreed (2026-12-06) |
| A14 | Prompts are versioned files in Git; the version is stored on each finding (`prompt_version`) and in the Langfuse trace. V1 is a sensible first prompt; V2 is written from weaknesses seen in V1 executions, not decided in advance. Model, tools, dataset, retrieval and tool budget stay fixed between them | Agreed (2026-12-06) |
| A15 | Manual structure (from M0 inspection). Word's automatic numbering is rebuilt from the document's numbering definitions, because paragraph text does not contain it. Every paragraph keeps its full hierarchy path, down to the deepest level (e.g., `OM-A 8.3.b.ii.(A).I`), so references to nested items resolve. A section is identified by manual + path, never by number alone (numbers repeat across manuals). Hierarchy and chunk boundaries are separate: chunks are section-aware, but not every level becomes a chunk; strategy and size limit are decided in M3. Tables are parsed in document order (up to half the content of some manuals). Front matter (approval pages, table of contents) is not indexed: it records approval rather than describing procedures, has no section path, and would add search hits that are not evidence. Citations use the section path, not page numbers (a DOCX has no fixed pages) | Agreed (2026-12-07) |
| A16 | Embedded text = the original chunk text plus its hierarchical context (manual > chapter > section title), so both where the text sits and what it says shape the vector. No LLM-generated summaries at ingestion: nothing is lost after a summary's cutoff, no dependence on a summary that may be wrong, and ingestion is faster and cheaper | Agreed (2026-12-07) |

## Architecture
| # | Decision | Status |
|---|---|---|
| R1 | Option A: compliance-api (owns all data, business logic, review) + ai-worker (stateless, SQS consumer, reads/writes only via compliance-api HTTP) | Agreed |
| R2 | Retrieval is an internal module of compliance-api with a strict boundary (depends only on documents/chunks) | Agreed |
| R3 | SQS jobs: ingest-document, plan-run, assess-requirement; retries then DLQ | Proposed |
| R4 | Python + FastAPI, Postgres + pgvector, S3, EC2 + Docker Compose, GitHub Actions CI/CD | Agreed |
| R6 | Database: Amazon RDS for PostgreSQL (pgvector) in deployment; PostgreSQL + pgvector in Docker for local dev and CI. Owner has full AWS access (course account or own account); IAM instance role design stands. RDS: PostgreSQL 16, not publicly accessible, reachable only from the app host's security group. The `vector` extension is created by the first Alembic migration (M2), not by hand, so local, CI and RDS get it the same way (2026-12-07) | Agreed (updated 2026-12-07) |
| R7 | The retrieval module is the only component that calls the embedding model (chunks at ingest and queries at search), so one embedding config exists | Proposed |
| R8 | The worker never holds AWS data credentials: it downloads files through short-lived presigned S3 URLs issued by compliance-api. At the IAM level this is not enforced in the MVP: see R11 | Proposed |
| R9 | Images built by CD (GitHub Actions) and pushed to Amazon ECR, tagged with the commit SHA (tags immutable); EC2 pulls them on deploy (no builds on the instance). CloudWatch: container logs + an alarm when the DLQ is not empty | Agreed for images (2026-12-07); CloudWatch proposed (M9) |
| R10 | Cost guards: OpenAI and Anthropic budget limits; per-requirement tool-call cap; login required for every action that spends tokens | Proposed |
| R11 | **Accepted MVP limitation: both containers share the EC2 instance role** (`aeroproof-ec2-role`, policy in `infra/iam/`). Containers on one EC2 host cannot have separate roles, and the worker needs the role for SQS. So the worker container *could*, by calling AWS directly: read and write objects in the documents bucket, send and receive on the jobs queue, and read the production config parameter `/aeroproof/prod/env`, which includes `DATABASE_URL` with the DB password. R1, R8 and "the worker has no DB or S3 credentials" are therefore enforced by code and configuration, not by IAM: the worker container receives only `API_BASE_URL`, `AWS_REGION`, `SQS_QUEUE_URL` and `SERVICE_TOKEN` (no `.env`), has no DB driver or S3 code, and gets files through presigned URLs. Limits that do hold: the role reaches only AeroProof's bucket, queue and ECR repositories, and an explicit Deny limits Parameter Store reads to `/aeroproof/prod/*` (the AWS managed SSM policy alone allows every parameter in the account). Production fix: separate roles per service (for example ECS task roles, or separate hosts) | Agreed (owner, 2026-12-07) |
| R12 | **Delivery path:** on merge to `main`, GitHub Actions assumes the AWS role `aeroproof-github-cd` through OIDC (no stored AWS keys; the trust policy accepts only `main` of this repository), builds and pushes both images to ECR, then deploys over **SSM Run Command** (no SSH, no open port 22): `infra/ec2/deploy.sh` of that commit writes `.env`, pulls, restarts, checks both `/health` endpoints report the commit SHA and runs a ping job through SQS. The course account's budget keeper stops EC2 several times a day, so CD starts the instance if it is stopped and waits for EC2 and the SSM agent before deploying. Because SSM runs commands as root with the instance role, the CD role can indirectly do whatever the instance can; SSM command output can be read by other administrators of the shared account, so deploy output never contains secrets. No automatic rollback in the MVP: a revert commit redeploys the previous version | Agreed (owner, 2026-12-07) |
| R13 | **Production host and config:** one EC2 `t3.medium` (Amazon Linux 2023, x86_64, standard CPU credits) with an Elastic IP, in `eu-north-1` (Stockholm) like every AeroProof resource, in the shared course AWS account. Production config (the `.env` for Docker Compose, including the DB password) is one SSM Parameter Store `SecureString`, `/aeroproof/prod/env`, written to the instance at each deploy, so a rebuilt instance gets its config back. All resources and the commands that created them: `infra/README.md` | Agreed (owner, 2026-12-07) |
| R14 | **Single reviewer account from config:** the reviewer's username and password hash are in the production config (`/aeroproof/prod/env`); no users table. Matches the single reviewer role (P4) with the least code. Login returns a JWT (HS256, 12 h, no refresh token); the worker uses a static service token; both as `Authorization: Bearer`, each accepted only on its own routes (public vs `/internal/*`) | Agreed (owner, 2026-12-08; token details 2026-12-09) |
| R15 | **Retries with a growing delay:** when a job fails, the worker makes the message visible again after 30 s × its receive count (about 30 s, then 60 s); after the 3rd receive SQS moves it to the DLQ. The M1 immediate retry spent all 3 attempts in about 50 ms, which does not survive a short outage such as an API restart during a deploy | Agreed (owner, 2026-12-08) |
| R16 | **HTTPS deferred to M8/M9**, chosen then as the simplest suitable solution while preparing the frontend and the demo; no Caddy or other reverse proxy before that. Until then: authentication is tested locally; the public HTTP endpoint is used for health checks only; authenticated testing on AWS goes through a secure tunnel (for example SSM port forwarding, which needs no new infrastructure). HTTPS must be in place before real company manuals are uploaded or real credentials are sent over the public internet | Agreed (owner, 2026-12-08) |
| R17 | **API contract** (`docs/api.md`): the error envelope gets an optional `details` object for data the client needs, first used for the existing document ID on a duplicate upload (409). Document status moves only forward and is set by the worker; a repeated status or any update to a final status (`ready`, `failed`) is answered 200 with the stored status, so stale or duplicate jobs stop quietly; an impossible step (`queued → ready`) is a 409, so bugs surface | Agreed (owner, 2026-12-09) |
| R18 | **Retrying a failed document = uploading the same file again:** the file is stored in S3 again, the existing `failed` document is reset to `queued` and gets a new ingest job (202, same ID); no extra endpoint. A failed upload whose job could not be queued is marked `failed` (`enqueue_failed`), so it can be retried the same way | Agreed (owner, 2026-12-09) |
| R5 | UI: Next.js + TypeScript + Tailwind + shadcn/ui; polished compliance workspace limited to MVP screens; Hebrew/RTL + mixed content. Frontend mostly delegated to Claude | Agreed |

## Rationale

### A2 — Deepen the assessment agent instead of adding a second agent
**Decision (2026-12-06).** Strengthen the existing assessment agent (`follow_reference`, state with accumulated evidence and queries tried, dynamic choice of next action). No second agent for regulatory change monitoring.

**Why.** Most steps of the proposed monitoring agent are deterministic: scheduled fetch, version diff, SQL joins from changed requirements to findings and evidence. The only new AI judgment would be classifying a change as substantive or editorial. It would also require reading regulation text to derive requirements, which A11 rejects. Deepening the existing agent improves the decisions that affect assessment quality, and the effect can be measured with the eval set (A13).

**Future work.** Regulatory change monitoring, and re-checking findings after a manual or requirement revision (S2 ②).

### A11 — Structured regulatory requirement library
**Decision.** Regulatory requirements are imported as predefined, individually identifiable records in PostgreSQL (the REQUIREMENT table, filled from XLSX/CSV). The system does not retrieve and interpret regulatory documents at run time to work out what the requirements are.

**Why.**
- **Controlled baseline.** The choice is intentional. A fixed set of requirement records reduces the AI's room for interpretation and the risk of overlooking, inventing or unintentionally modifying a regulatory requirement.
- **Predictable, traceable, auditable.** Every finding points to one fixed requirement record, so the assessment process is more deterministic in nature: predictable, traceable and auditable. This does not claim that the AI workflow itself is fully deterministic. Planning and assessment are still LLM steps.
- **Clear division of responsibility.** The AI selects relevant requirements (A1), decomposes them into obligations (A2) and evaluates evidence from company manuals. It does not define the regulatory requirements.
- **Data-driven, not hardcoded.** The library is data. It can be expanded or updated by importing requirements, without changing application code (D4).

**Limits.** This approach does not guarantee completeness. It depends on the quality of the imported requirements and on the human approval of the assessment checklist (A1).

**Alternative not chosen.** Retrieving and interpreting regulatory documents dynamically at run time would let the AI decide what each requirement says. That would undermine the controlled baseline and make a finding harder to trace back to a stable requirement.

## Process
| # | Decision | Status |
|---|---|---|
| W1 | The owner implements the core components hands-on, with Claude as mentor: API design and service communication, parsing and chunking, embeddings and hybrid retrieval (vector search, RRF), the LangGraph agent, prompts and evaluation, deterministic validation and business logic, AWS and CI/CD. Routine CRUD, boilerplate, frontend and repetitive code are delegated. Work proceeds milestone by milestone | Agreed (2026-12-06) |

## Open
- None. (HTTPS: decided in R16.)
