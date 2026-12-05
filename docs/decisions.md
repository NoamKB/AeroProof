# Decision Record — Aviation Compliance Platform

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
| S3 | Out: MCP, multi-role/multi-tenant, OCR of scanned PDFs, editing manuals, tracking regulator updates | Agreed |
| S4 | Build order: repo/CI/CD/AWS + eval datasets → data model, import, ingestion, hybrid search → assessment agent → planning, runs, matrix, review, export → frontend → failure paths, Langfuse, evals → cut-line features. If behind schedule inside the MVP, simplify: CloudWatch alarm → page refresh instead of live progress → CSV instead of XLSX → build images on EC2 instead of ECR. (Moved out of spec.md for the 4-page limit; belongs in the implementation plan) | Proposed |

## Data
| # | Decision | Status |
|---|---|---|
| D1 | Real-world aviation documents may be used where authorized (educational purposes) for development and validation; not committed to the repo; company/source not identified | Agreed |
| D2 | Evaluation uses synthetic or controlled datasets with predefined expected outcomes (ground truth): about 40 requirements across 4–5 topics; manuals with planted covered / partial / contradicted / missing cases | Agreed |
| D3 | Separate eval datasets for planning (recall) and assessment (status accuracy, quote-verification rate). They form a repeatable baseline for every change to chunking, retrieval, prompts, agent logic and LLM selection | Agreed |
| D4 | System is data-agnostic: works with any regulation list and manuals, no code change | Agreed |

## AI
| # | Decision | Status |
|---|---|---|
| A1 | Planning = one structured LLM call: request + requirement library → selected IDs + reason each; biased to inclusion; shows nearest excluded. Pre-fills an editable checklist; manual selection is the fallback | Agreed |
| A2 | Assessment = the one real agent (LangGraph): split requirement into obligations → loop: search / read_section → per-obligation covered or not found → status + quotes | Agreed |
| A3 | Loop bounded (≈3 search rounds); exhausted budget → "No evidence found" | Agreed |
| A4 | Hybrid retrieval (pgvector + Postgres full-text), always across all manuals in the corpus | Agreed |
| A5 | Every quote verified in code by compliance-api to exist in its cited chunk before a finding is saved | Agreed |
| A6 | All LLM calls traced in Langfuse | Agreed (course requirement) |
| A7 | Chat LLM: Claude Opus 5.5 (`claude-opus-5-5`) via the Anthropic API, using the owner's $100/month API credits. Model configurable (env setting); OpenAI chat is the fallback if credits run out. No self-hosted models. Optional, time-boxed model comparison only after the MVP works | Agreed |
| A8 | Embeddings: OpenAI `text-embedding-3-large` at 1536 dimensions, chosen independently of the chat model; fixed for the project. **Why: Hebrew support.** One multilingual model puts Hebrew and English text in the same vector space, so a Hebrew requirement can find evidence in an English manual and the reverse. It also covers a gap in keyword search: Postgres full-text has no Hebrew stemmer, and Hebrew attaches prefixes ("and", "the", "in", "to", "from") to the word itself, so exact-word matching misses many relevant passages. Hebrew retrieval quality is an assumption until measured on the eval set (D3) | Agreed |
| A9 | The LLM labels each obligation (covered / contradicted / not found); code in compliance-api derives the finding status deterministically (any contradicted → Possibly non-compliant; all covered → Covered; none covered → No evidence found; else Partial) | Proposed |
| A10 | An unverifiable quote is dropped and its obligation becomes "not found"; the drop is logged in the trace | Proposed |
| A11 | Structured regulatory requirement library: requirements are imported (S1) as predefined, individually identifiable records in PostgreSQL. The AI selects, decomposes and assesses them; it never defines them. Full rationale under [Rationale → A11](#a11--structured-regulatory-requirement-library). Clarifies existing design (S1, D4, A1, A2); no change to architecture or scope | Agreed (2026-12-04) |

## Architecture
| # | Decision | Status |
|---|---|---|
| R1 | Option A: compliance-api (owns all data, business logic, review) + ai-worker (stateless, SQS consumer, reads/writes only via compliance-api HTTP) | Agreed |
| R2 | Retrieval is an internal module of compliance-api with a strict boundary (depends only on documents/chunks) | Agreed |
| R3 | SQS jobs: ingest-document, plan-run, assess-requirement; retries then DLQ | Proposed |
| R4 | Python + FastAPI, Postgres + pgvector, S3, EC2 + Docker Compose, GitHub Actions CI/CD | Agreed |
| R6 | Database: Amazon RDS for PostgreSQL (pgvector) in deployment; PostgreSQL + pgvector in Docker for local dev and CI. Owner has full AWS access (course account or own account); IAM instance role design stands | Agreed |
| R7 | The retrieval module is the only component that calls the embedding model (chunks at ingest and queries at search), so one embedding config exists | Proposed |
| R8 | The worker never holds AWS data credentials: it downloads files through short-lived presigned S3 URLs issued by compliance-api | Proposed |
| R9 | Images built in CI and pushed to Amazon ECR; EC2 pulls them on deploy (no builds on the instance). CloudWatch: container logs + an alarm when the DLQ is not empty | Proposed |
| R10 | Cost guards: OpenAI and Anthropic budget limits; per-requirement tool-call cap; login required for every action that spends tokens | Proposed |
| R5 | UI: Next.js + TypeScript + Tailwind + shadcn/ui; polished compliance workspace limited to MVP screens; Hebrew/RTL + mixed content. Frontend mostly delegated to Claude | Agreed |

## Rationale

### A11 — Structured regulatory requirement library
**Decision.** Regulatory requirements are imported as predefined, individually identifiable records in PostgreSQL (the REQUIREMENT table, filled from XLSX/CSV). The system does not retrieve and interpret regulatory documents at run time to work out what the requirements are.

**Why.**
- **Controlled baseline.** The choice is intentional. A fixed set of requirement records reduces the AI's room for interpretation and the risk of overlooking, inventing or unintentionally modifying a regulatory requirement.
- **Predictable, traceable, auditable.** Every finding points to one fixed requirement record, so the assessment process is more deterministic in nature: predictable, traceable and auditable. This does not claim that the AI workflow itself is fully deterministic. Planning and assessment are still LLM steps.
- **Clear division of responsibility.** The AI selects relevant requirements (A1), decomposes them into obligations (A2) and evaluates evidence from company manuals. It does not define the regulatory requirements.
- **Data-driven, not hardcoded.** The library is data. It can be expanded or updated by importing requirements, without changing application code (D4).

**Limits.** This approach does not guarantee completeness. It depends on the quality of the imported requirements and on the human approval of the assessment checklist (A1).

**Alternative not chosen.** Retrieving and interpreting regulatory documents dynamically at run time would let the AI decide what each requirement says. That would undermine the controlled baseline and make a finding harder to trace back to a stable requirement.

## Open
- Which components the owner implements personally (planning phase, not spec)
