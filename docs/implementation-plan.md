# AeroProof — Implementation Plan

**Goal:** a deployed, working AeroProof that runs one realistic end-to-end compliance scenario and shows measured Agentic RAG value.
**Spec:** `docs/spec.md` · **Decisions:** `docs/decisions.md` · **Due:** 2026-12-12 (staff review 2026-12-15)

This is a living plan. Milestones are fixed; the detailed tasks of each milestone are written when it starts, using what the previous milestone taught us.

## How we work (every milestone)
1. **Branch** from `main` (`feat/<milestone>`); the owner runs git.
2. **Brief:** the concepts to understand + the interfaces to agree on (names, signatures, data shapes). Short.
3. **Build:** the owner writes the parts marked *Owner*; Claude mentors (hints, review, no full solutions). Claude writes the parts marked *Delegated* against the agreed interfaces.
4. **Verify:** the acceptance criteria below, with real command output.
5. **PR → CI green → merge → CD.** If the design changed, update `spec.md` in the same PR.

## Global constraints (from the spec)
- Python + FastAPI (3.12); PostgreSQL + pgvector; `text-embedding-3-large` at 1536 dims; chat model from env (default `claude-opus-5-5`).
- ai-worker has no DB or AWS data credentials; it uses compliance-api over HTTP with a service token, and files via presigned S3 URLs.
- Every non-2xx response: `{error: {code, message, request_id}}`.
- Status derivation and quote verification live in compliance-api, never in the LLM.
- Agent tools: `search`, `read_section`, `follow_reference`; at most 10 tool calls per requirement.
- Every LLM and tool call traced in Langfuse with `run_id`, `requirement_id`, `prompt_version`.
- Real manuals never in Git (`data/` is git-ignored). No AI attribution in commits or PRs. No work on `main`.
- Python tooling: uv per service (`pyproject.toml` + committed `uv.lock`, dev dependency group, `uv sync --locked` in CI and Docker).
- AWS: shared course account, region `eu-north-1`; every resource tagged `Project=aeroproof`, `Owner=noam` and recorded in `infra/README.md`.

## Repository layout (target)
```
compliance-api/   app/{auth,requirements,documents,runs,findings,review,export,retrieval,internal}/ · alembic/ · tests/
ai-worker/        worker/{consumer.py, api.py, ingest/, planning.py, agent/{state,nodes,tools,graph}.py} · prompts/ · tests/
frontend/         Next.js app
evals/            datasets/ · run_eval.py · metrics.py · results/   (the M6 baseline runs in the worker: worker/agent/baseline.py, A24)
infra/            AWS setup scripts + README (CLI, no Terraform)
.github/workflows/ ci.yaml · cd.yaml          docker-compose.yml          data/ (git-ignored)
```

## Milestones

### M0 — Before approval: access, data inspection, open questions
- **Build:** give staff access to the repo; inspect a representative subset of real manuals **locally** (no external calls): file formats, section-numbering patterns (HE/EN), how references are written, headers/footers, tables, scanned pages. Notes stay in `data/` (git-ignored).
- **Decide:** de-identification method (see Data below), the authorization answer, and Langfuse Cloud vs. self-hosted if Langfuse Cloud is not authorized.
- **Owner:** all of it. Claude: inspection helpers on request.
- **Done when:** staff can open PR #1; written list of numbering and reference patterns with examples; the authorization question answered or explicitly parked.
- **Outcome (2026-12-07):** repo public; findings in `data/m0/notes.md` (git-ignored); authorization answered (D1); decisions recorded in `decisions.md` (D1, D3, A4, A15, A16); spec updated (page nullable, real reference examples).

### M1 — Walking skeleton and delivery pipeline
- **Build:** repo layout, `docker-compose` (Postgres + pgvector, both services), `/health` on both services; CI (lint, tests); AWS: EC2 with IAM role, RDS, S3, SQS + DLQ (redrive after 3 receives), ECR; CD on merge (build → ECR → deploy → poll `/health`). GitHub → AWS via OIDC role (no long-lived keys).
- **Understand:** IAM roles vs. access keys, SQS visibility timeout and redrive, how CD reaches EC2.
- **Owner:** AWS resources and IAM policies, the GitHub Actions workflows. **Delegated:** service scaffolding, Dockerfiles, compose file.
- **Done when:** a PR runs CI; merging deploys and `/health` answers on the public URL; the worker logs a test SQS message; a message that always fails ends up in the DLQ.
- **Status: completed (2026-12-07).** Verified on AWS after merge (commit `78813a1`):
  - **CI:** lint, tests and Docker build on every PR, required by the `protect-main` ruleset (PRs #2–#4 green).
  - **CD on merge:** OIDC login as `aeroproof-github-cd`, images pushed to ECR, deploy over SSM; both services on the instance reported version `78813a1`; public `http://13.53.103.7/health` → `{"status":"ok","service":"compliance-api","version":"78813a1…","db":"ok"}` (RDS reached with the config from Parameter Store).
  - **Test SQS message:** the deploy's smoke ping job was received and logged by the worker on every deploy (`deploy-<run>-<attempt>`).
  - **DLQ:** an always-failing ping job was received 3 times (`receive_count` 1–3, each failed) and SQS moved it to `aeroproof-jobs-dlq` within ~10 s; that test message was then deleted.
  - **Instance stopped (budget keeper, decisions R12):** with EC2 stopped, a manual CD run found `stopped`, started it, waited for the SSM agent, skipped the build (images already in ECR) and deployed; health and smoke checks passed, ~1 min in total.
  - **Fixed during the first deploy:** the OIDC trust policy had to match GitHub's immutable subject claim (PR #3); `IMAGE_REGISTRY` had to include the ECR `aeroproof` namespace (PR #4).
  - All AWS resources and how they were created and checked: `infra/README.md`.

### M2 — API contract, data model, service communication
- **Build:** SQLAlchemy models + Alembic migrations for §7 (the first one creates the `vector` extension, decisions R6); JWT login and service-token auth (FR-1); error envelope; requirement import (FR-2); document upload with sha256 duplicate → 409 (FR-3); job enqueue; worker consumer with idempotent handling and failure reporting on the 3rd receive.
- **Understand:** REST resource design, internal vs. public endpoints, idempotency under at-least-once delivery.
- **Owner:** endpoint contract (incl. `/internal/*`), auth, worker consumer loop + failure path. **Delegated:** CRUD handlers, import parsing, migration boilerplate.
- **Done when:** API tests (TestClient + Postgres container, moto for S3/SQS) cover auth, errors, 409, import; upload → job → worker fetches via presigned URL → document status reported.
- **Status: completed (2026-12-09).** Merged as PR #8 (merge commit `ce06107`) and deployed by CD. Contract in `docs/api.md`; decisions D5, D6, R14–R18.
  - **Tests:** 87 automated tests (62 API against a Postgres container with moto for S3/SQS, 25 worker), green locally and in CI (run 48271822801).
  - **Deploy:** CD run 48274777464 green. Migration `0001` (`vector` extension + 8 tables) ran on RDS before the restart; both services reported `ce06107`; public `/health` → `db: ok`; the smoke ping job was processed.
  - **Verified on AWS** (owner, by hand, 2026-12-09): login, JWT authorization in Swagger UI, authenticated GET requests.
  - **Verified locally only** (full stack in Docker with moto, run twice from an empty database): requirement import; upload → SQS → worker downloads through a presigned URL → `ready`; a duplicate delivery is skipped; a failing download is retried after 30 s and 60 s, then the document is `failed` (`download_failed`) and the message is in the DLQ; uploading the failed file again → `ready`; the same file again → 409. No presigned URLs in the logs.
  - **Not verified on AWS:** the upload-to-worker flow (upload → queue → worker → document status). It is checked on AWS in M3, with real ingestion (see M3 Done when).
  - **Fixed during M2:** presigned URLs leaked into the worker logs (HTTP client request logging and chained exceptions); the deploy now runs migrations before restarting, so migrations must only add (never rename or drop in the same deploy).

### M3 — Ingestion and hybrid retrieval
- **Build:** PDF/DOCX parsing and section-aware chunking (worker); embedding + indexing, vector search, full-text search, RRF, `POST /internal/search`, section read, `GET /internal/sections/resolve` (retrieval module, API).
- **Understand:** pgvector distance and HNSW index, `tsvector` with the `english` config (decisions A18), RRF (`1/(k+rank)`, k = 60), why chunks keep `section_path`.
- **Owner:** chunker, embedding calls and batching, both queries, RRF, reference resolution. **Delegated:** parser library wiring, index migrations. *2026-12-09: the owner decided the design (decisions A17–A20, D7, D8, R19) and asked Claude to implement the Owner parts too; the owner studies the code after the milestone.*
- **Done when:** table-driven unit tests for chunker (HE/EN), RRF and reference resolution; on the controlled corpus, a hand-written set of ~10 queries finds the expected section in the top 5; the full hierarchy path of real-manual sections (A15) matches what Word shows, and nested references (e.g. `8.3.n`) resolve. On AWS, through the SSM tunnel, with a synthetic file: upload → worker → chunks stored → `ready`, and a search returns its chunks (this also covers the upload-to-worker flow not verified on AWS in M2).

- **Agreed tasks (2026-12-09), in order:**
  1. Migration `0002` (only adds): `chunks.seq`, `paths`, `context`; HNSW (cosine), GIN on `tsv` and `paths`, `(document_id, seq)`.
  2. Worker `worker/ingest/`: DOCX parser (Word numbering rebuilt from the M0 scripts; tables in document order; front matter skipped), PDF parser (page by page), chunker (A17).
  3. API `app/retrieval/`: embeddings (A8, R19), `PUT …/chunks` (replace, status rechecked under the lock), search + RRF (A18), section read and reference resolution (A19, A20).
  4. Worker ingest job: parse → chunk → `PUT …/chunks` → `ready`.
  5. Retrieval check (D8): `evals/synthetic_manuals.py`, `evals/retrieval_check.py`, `evals/datasets/retrieval_synthetic.json`; owner's real-corpus queries in `data/`.
  6. Verification on AWS after deploy (runbook §7), with the synthetic manuals.
  7. Remove obsolete M2 test documents marked `ready` without ingestion, after checking which records and S3 objects they are.
- **Status: completed (2026-12-10).** Merged (PR #9, fix PR #10) and deployed (2026-12-09); every acceptance criterion verified: unit tests, synthetic retrieval check (D8a, 11/11), real-corpus check (D8b, 8/10), the owner's A15 check against Word, nested reference resolution, and the AWS end-to-end check. Known limitation carried into M5: the A20 form below.
  - **Tests:** 120 API (from 62) and 54 worker (from 25), green locally: parser cases from the M0 findings (chapters from 0 and 1, missing start value, skipped parent level, empty numbered item, front matter, merged cells, other lists, annexes, Hebrew), chunker (HE/EN, splitting, tables), reference parsing (23 forms), RRF, chunk replacement and status recheck under the lock, search (stemming, OR, stop words, ready only, Hebrew vs English), section cap, resolve (nested, stale, ambiguous).
  - **Local stack (fake embeddings), 2026-12-09:** both synthetic manuals `ready` in about 1 s (12 and 6 chunks); search, section read and resolve answer as specified; retrieval check hit@5 10/11, MRR 0.84. Fake embeddings only match shared words, so this number checks the pipeline, not retrieval quality: the one miss is the Hebrew query.
  - **Task 7:** the deployed database had no documents (0 documents, 0 requirements; S3 bucket empty), so nothing was deleted on AWS. Four local test documents (`ready`, 0 chunks) were removed from the local Docker database.
  - **AWS check (task 6), 2026-12-09, through the SSM tunnel, version `67fe8d0`:** both synthetic manuals `ready` (worker log `blocks=26 chunks=12` and `blocks=14 chunks=6`); 12 + 6 chunks stored, each with a 1536-dimension embedding from OpenAI (`EMBEDDINGS_FAKE` unset, embedding calls `200 OK`); search "NVG training" → `('OM-D', '3.2.a', 1, 1)` first, ranked first by both vector and full-text search; DLQ 0. This also closes M2's AWS gap (upload → worker → `ready`).
  - **Found on the way:** (1) the OpenAI account had no credits (`429`): every attempt failed and nothing was stored, as designed; the owner added credits. (2) A startup race: after a server start the worker took a job before the API listened; on the job's last attempt the failure could not be reported, so both documents stayed `processing` with their jobs in the DLQ. Fixed in PR #10 (decisions R20: poll only while the API is ready; 5 new worker tests, 59 total); on AWS the worker logged `not ready` for 5 s after the deploy, then polled. Recovery as in runbook §4: both documents set `failed` through the status endpoint, uploaded again (same IDs), then only their 2 DLQ messages deleted.
  - **Retrieval check, synthetic set, real embeddings (D8a), 2026-12-09, local stack (fresh database, `EMBEDDINGS_FAKE=false`):** both manuals `ready` (12 + 6 chunks, embeddings from OpenAI); hit@5 **11/11**, MRR **0.91** (fake embeddings: 10/11, 0.84). The Hebrew query now finds its English section at rank 2 (vector search only, A18); one English query (CRM training) also at rank 2. Only 18 chunks and 11 queries written with the manuals: this shows the pipeline works with the real model, not general retrieval quality.
  - **Retrieval check, real corpus (D8b), 2026-12-09, local stack, real embeddings:** OM-A, OM-C, OM-D, SMS ingested (745 chunks, no chunk above 4,000 characters, none failed). 10 queries in `data/` (written by Claude at the owner's request from the parsed chunks, run by the owner; 4 at depth 4–5, 2 on tables, 1 in Hebrew; requirement-style wording and synonyms). **hit@5 8/10, MRR 0.50.** Hits at ranks 1, 1, 1, 2, 2, 2, 3, 5. Misses: (1) an English query whose section vector search ranked **1st** but full-text ranked 37th: RRF placed it 6th, behind chunks sharing common words (A18 OR matching); (2) the Hebrew query: full-text matched a Hebrew-language appendix of another manual (rank 1), and vector search put the expected English section 7th; the same question in English ranks it **1st**. Ten queries are a small sample, so these are signs, not measurements: the second miss supports A18's consequence (the M5 agent searches in English); the first is input for A4 (fusion weighting or reranking only if the M4 evaluation shows the same pattern).
  - **A15 check, 2026-12-10, local stack:** the owner compared 8 section paths (2 per real manual, depth 3–5, including tables) with the rendered Word manuals: all 8 match. Each of the 8 is stored exactly in a chunk's `paths` (not only as a parent `section_path`). `GET /internal/sections/resolve`: 14/14 reference forms for these paths resolve to the right chunks (`Part A …`, `OMA …`, a space instead of a dot (`3 a` for `3.a`), `(A)` written with or without a dot, no manual named with `from`). References written inside the real manuals: 56 distinct, extracted by pattern, resolved with `from` = the chunk they appear in: 50 found; of the 6 not found, 2 name OM-B (not loaded, D7), 1 is stale (its section does not exist in the manual), 2 were cut by the extraction pattern (the full reference resolves: one found, one names MCM, not loaded), and **1 is a discrepancy**: a reference that writes a lettered level without parentheses (`….ix.B` for `….ix.(B)`) is not resolved, though the item exists. The 50 found were checked for existence in the right manual, not each for its intended meaning.
  - **A15 discrepancy, owner decision 2026-12-10:** recorded as a known limitation of A20 (a lettered level written without parentheses is not resolved; the agent falls back to `search`); fixed with a test early in M5, when the agent starts using `follow_reference`.

### M4 — Controlled evaluation dataset (can run alongside M3)
- **Build:** synthetic manuals + requirement library (~40 requirements, 5 topics); ~15 assessment cases with expected status, expected section paths per obligation and a type tag; ~10 planning requests over the expert-written IFR requirement library, each with manually defined expected requirements (recall first, then precision). Stored in `evals/datasets/`.
- **Owner:** writes or approves every expected outcome (never taken from system output). **Delegated:** drafting synthetic manual text and the file schema/loader.
- **Done when:** the dataset validates against its schema and ingests through M3's pipeline.
- **Owner decisions (2026-12-10):** the dataset schema below is approved; Claude drafts all content (requirements, synthetic manuals, cases, planning requests) and the owner approves every expected outcome; the planning requests stay local in `data/` (over the IFR library there), not committed.
- **Files:** `evals/datasets/requirements_m4.csv` (40 requirements, 5 topics × 8, refs `EVAL-*`, one in Hebrew; the D6 import format); `evals/m4_manuals.py` (synthetic OM-A, OM-C, OM-D with planted evidence; `--paths` lists every section path); `evals/datasets/assessment_cases.json` (15 cases: 5 covered, 4 partial, 3 possibly non-compliant, 3 no evidence found; 6 single section, 3 spread across manuals, 3 cross-reference, 3 condition or exception); `evals/eval_dataset.py` (validator: library through the API's own import parser; case types, labels, section format and existence; expected status must follow from the labels by A9; planning refs exist in their library).
- **Status: completed (2026-12-10).** The owner approved the 40 requirements, the 15 cases (expected statuses, distribution, format) and the schema. Review findings addressed: C11's obligation keeps the commander's authority (supported by OM-A 3.1.e.i); every expected label was checked against the stored text of the generated manuals, not only the section's existence (the contradictions in C03, C05, C08 state other values than the requirement; none of the terms of C13–C15 or of the missing obligations in C02, C07, C10, C12 occur anywhere in the corpus).
  - **Checks:** validator `valid` (with `--manual-paths` and the planning set); isolated local stack, fake embeddings: 40 requirements imported, 3 manuals `ready` (28 + 6 + 12 chunks), every generator item path equal to the parser's (heading-only paths absent, A17), 20/20 expected sections resolve, the 3 planted cross-references resolve to their evidence from the chunk they are written in.
  - **Planning set (local, D4):** `data/requirements/ifr_library.csv` (the IFR library adapted once to the D6 import format: 45 rows, refs `IFR-<section>`, Hebrew) and `data/planning_requests.json` (10 requests, 2 in Hebrew, 1–5 expected refs each, taken from the regulation text and the library's expert IFR/VFR relevance columns). Validated against the adapted library.
  - **Carry into M6 (cross-reference cases C04, C09, C10):** the **last** expected section is the evidence; the earlier ones are the referring sections. The evidence sections were written to state the rule on their own, so an agent that reaches them directly has sufficient evidence: M6 scores evidence completeness on the evidence section and does not require the referring one.

### M5 — Assessment agent (built progressively)
- **Build, in steps, each tested before the next:** ① state + `decompose` node (structured output) ② tools as HTTP calls to the API ③ agent node ↔ tool node loop with the conditional edge and the 10-call cap ④ `finalize` → `POST finding`; API side: quote verification + status derivation ⑤ Langfuse tracing, `prompts/assess_v1.md`.
- **Understand:** LangGraph state reducers, nodes, conditional edges, tool calling, structured output and schema repair.
- **Owner:** state, nodes, edges, cap, prompt V1, quote verification, status derivation. **Delegated:** API client, Pydantic plumbing, the scripted fake-model test fixture (reviewed together). *2026-12-10: the owner delegated the API side (quote verification, status derivation, finding upsert, `POST /runs`) and implemented the agent (state, decompose, tools, loop, routing and cap, finalize) with Claude as reviewer; then delegated prompt V1, job wiring, tracing and the real-run check.*
- **Done when:** worker tests with the scripted fake model cover loop bound, follow-reference, not-found, contradiction, schema repair; unit tests cover verification and derivation; a real run on 3 eval cases shows the full tool sequence in Langfuse and saves findings with verified quotes.
- **Status: completed (2026-12-10).** All three done-when items met: the scripted-model tests and the verification and derivation unit tests pass, and the real run (Claude Opus 5.5, local M4 stack, fake embeddings) assessed 3 eval cases with the full tool sequence in Langfuse and saved findings with verified quotes.
  - **API (compliance-api):** `app/findings.py` (quote normalization and verification, A9 derivation, `POST /internal/run-items/{id}/finding` idempotent upsert, reviewed findings kept, cited chunks only from `ready` documents); `app/runs.py` (`POST /runs`: one item + one job per requirement, the job payload carries the requirement, 409 `no_ready_documents`); resolver parentheses fix (A20).
  - **Worker:** `worker/agent/{state,nodes,tools,graph}.py` (owner), `schemas.py`, `model.py`, `prompts.py`, `tracing.py`; `prompts/assess_v1.md`; `jobs.assess_requirement`; non-retryable `invalid_model_output` (R21); decisions A21–A23.
  - **Checks:** compliance-api 165 tests; ai-worker 115 tests (contract tests for the loop bound, follow-reference, not-found, contradiction, schema repair, finalize transcript; node, tool, job, consumer and prompt tests); ruff clean; worker image builds and loads the prompts.
  - **Real run (run 3, `evals/m5_real_run.py C01 C03 C04`, 2026-12-10):** all 3 statuses as expected, 5/5 quotes verified, 0 dropped, about 51 s in all. Per case (tool calls · model calls · input/output tokens · cost · trace latency):

    | Case | Type | Expected → derived | Tools | Model calls | Tokens in / out | Cost | Latency |
    |---|---|---|---|---|---|---|---|
    | C01 `EVAL-FUEL-01` | single section | covered → covered | 2 × search, read_section | 5 | 15,685 / 1,132 | $0.085 | 13.5 s |
    | C03 `EVAL-FUEL-04` | condition or exception | possibly non-compliant → possibly non-compliant | 3 × search, read_section | 5 | 19,119 / 1,587 | $0.108 | 16.7 s |
    | C04 `EVAL-FUEL-05` | cross-reference | covered → covered | 2 × search, read_section | 5 | 15,841 / 826 | $0.080 | 10.6 s |
    | Run | | 3/3 | 10 | 15 | 50,645 / 3,545 | $0.273 | |

    Each trace: decompose → 3 agent turns (2 with tool calls, parallel calls in both) → finalize; every observation carries `run_id`, `run_item_id`, `requirement_id`, `prompt_version`, `model`; session `run-3`; each finding stores its trace id. Costs are Langfuse's, from its managed price for `claude-opus-5-5` ($4 / $20 per million input / output tokens, not checked against Anthropic's price list), counting each model call once (below).
  - **Deployed (2026-12-11):** PR #15 merged (`310d121`); CD deployed it (both services report `310d121`, smoke job processed). The worker has the Anthropic and Langfuse keys from `/aeroproof/prod/env` (checked set, without values) and no `DATABASE_URL`; Langfuse's auth check and Anthropic's model lookup succeed. One synthetic assessment on AWS (run 1, `TEST-M5-1`, NVG training against the two synthetic manuals, the only documents there): `covered`, 2/2 quotes verified (OM-A 2.2.a, OM-D 3.2.b), 0 dropped, 4 tool calls (2 × search, 2 × read_section), 5 model calls, 16.3 s trace, $0.090, session `run-1`, trace id stored on the finding; queue and DLQ 0.
  - **Langfuse environments (2026-12-11, decisions A23):** traces are `development` locally, `production` on AWS (`deploy.sh`), `evaluation` for M6 runs; the session id is `<environment>-run-<id>`. Verified offline with the real SDK: one job's exported spans all carry the configured environment and the prefixed session id. The AWS reviewer-token check (runbook §7, "Assessment on AWS") stays an operator-only method until M7 (owner, 2026-12-11). **Open:** check one AWS trace in Langfuse's `production` environment at the next normal server start, not by starting EC2 for it (owner, 2026-12-11); it should also be tagged `assess_v2` (A25).
  - **Observed, carry into M6:**
    - **C04 did not call `follow_reference`:** its first search returned the evidence (OM-A 4.1.c) at rank 1 and the referring section (2.1.f, "as stated in Part A 4.1.c") at rank 2, so the target was already in hand; the finding cites both. The real run therefore did not exercise `follow_reference` (the contract tests do). Cross-reference cases test reference following only when search misses the target (M4 carry note).
    - **Every model call was traced twice (fixed 2026-12-11):** the LangChain `ChatAnthropic` generation and, inside it, the Anthropic SDK's own OpenTelemetry span `anthropic.messages.create` (built into `anthropic` 2.19, exported by Langfuse's OpenTelemetry pipeline), with identical tokens and cost, so Langfuse sums over all generations doubled tokens and cost. Fix: `ANTHROPIC_OPEN_TELEMETRY: "false"` for ai-worker in `docker-compose.yml` (A23).
      - *Verified offline:* langchain-anthropic passes no `open_telemetry` option, so the SDK reads the variable; with the Anthropic API mocked and Langfuse's exporter in memory, one `ChatAnthropic.invoke` with the Langfuse callback exports `anthropic.messages.create` + the `ChatAnthropic` generation without the variable, and only the `ChatAnthropic` generation, with the same usage, with it.
      - *Verified:* Langfuse's managed price for `claude-opus-5-5` equals Anthropic's pricing page (2026-12-11): $4 input, $20 output, $5 / $8 cache write (5 min / 1 h), $0.20 cache read per million tokens, no long-context surcharge. Langfuse prices reasoning tokens as output; the pricing page does not state this. Run 3's costs above already used these prices.
      - *Verified on AWS (2026-12-11, run 1 below):* one `ChatAnthropic` generation per model call (5 calls, 5 generations, no `anthropic.messages.create`); every node, tool call and metadata field traced; trace totals equal the sum of the 5 calls (16,728 input / 1,133 output tokens, $0.0896 = tokens × the official price). Run 3's traces stay doubled: count only `name = ChatAnthropic` for them.
      - *Trade-off:* SDK-level retries (`max_retries=2`, rate limits and overloads) were visible only in the SDK span; now they show only as a longer `ChatAnthropic` latency. Failed attempts are not billed.
    - Prompt caching is not used (0 cached tokens); each agent turn resends the history.

### M6 — Evaluation harness and prompt experiment
- **Build:** `evals/run_eval.py` running three configurations on the same dataset (Simple RAG baseline: one search + one call, same model, schema and verification · agent + V1 · agent + V2); metrics (status accuracy + confusion matrix, evidence completeness, quote-verification rate, latency, cost); scores to Langfuse; `evals/results/` summary.
- **Order:** run baseline + V1 → read V1 traces → write V2 for the failures actually seen → run V2.
- **Owner:** baseline, metric definitions, trace analysis, V2. **Delegated:** script plumbing, report formatting.
- **Measurement (owner, 2026-12-11):** the same model instrumentation in all three configurations (the model is called through `ChatAnthropic` with the Langfuse callback, in the process that has `ANTHROPIC_OPEN_TELEMETRY=false`), so each model call is one generation; eval runs trace into the `evaluation` environment (`LANGFUSE_TRACING_ENVIRONMENT=evaluation`); latency is the assessment's own execution time, without SQS queue time; costs are Langfuse estimates (tokens × Langfuse's model price), reported as such and not reconciled with Anthropic billing. Verify the M5 tracing fix on the first eval run (M5 status, "Every model call was traced twice").
- **Done when:** a committed results table for all three configurations, read per case type, with links to each configuration's Langfuse session (`evaluation-run-<id>`), whose traces carry the per-case scores (`status_correct`, `evidence_completeness`, `quote_verification_rate`). Langfuse dataset runs are not used: attaching existing traces to a dataset run (`POST /dataset-run-items`) is deprecated, and the SDK's experiment runner would time the harness waiting on SQS, not the assessment (owner, 2026-12-11).
- **Agreed (owner, 2026-12-11):** Claude implements the Owner parts; the owner approves the metric definitions (`evals/metrics.py`) and the V2 changes before the V2 run. Configuration chosen by the worker setting `ASSESS_PROMPT_VERSION`, no API change (A24). Eval stack: a separate local project `aeroproof-m6` with real embeddings (the M4 stack is stopped, not deleted). One run per configuration. Baseline: the requirement text as the one query, top 8, no decomposition, the same schema and repair. Langfuse links committed in the results. **No change to the production prompt until the owner has compared all three configurations on every metric** (accuracy, evidence completeness, quote verification, cost, latency).
- **Files:** `ai-worker/worker/agent/baseline.py`, `ai-worker/prompts/{baseline_v1,baseline_v2,assess_v2}.md`, `ASSESS_PROMPT_VERSION` (worker settings, `docker-compose.yml`), `evals/metrics.py`, `evals/run_eval.py` (`setup`, `run`, `report`), `evals/results/`; runbook §6 "M6 evaluation".
- **Status: completed (2026-12-11).** Four configurations, one run each, on the local `aeroproof-m6` stack with real embeddings and Claude Opus 5.5; full results, per case and per type, in `evals/results/m6_results.md` with links to the Langfuse sessions `evaluation-run-1` to `-4` (scores on every trace). Two error counts added with the owner (2026-12-11): a false claim of full compliance (derived `covered`, expected not) and missed evidence (not every expected section cited).

    | | baseline_v1 | assess_v1 | baseline_v2 | assess_v2 |
    |---|---|---|---|---|
    | Status accuracy | 14/15 | 13/15 | 15/15 | 15/15 |
    | False claims of full compliance | 1 (C10) | 0 | 0 | 0 |
    | Cases with missed evidence | 0 | 2 (C02, C10) | 0 | 0 |
    | Evidence completeness | 100% | 83% | 100% | 100% |
    | Quote verification | 23/23 | 18/18 | 23/23 | 24/24 |
    | Latency per case, mean | 4.8 s | 17.4 s | 5.1 s | 17.3 s |
    | Cost per case (Langfuse estimate) | $0.022 | $0.136 | $0.023 | $0.135 |

  - **V1 failures (traces read):** in C02 and C10 `decompose` kept two separately checkable parts in one obligation (V1's rule kept a limit with the duty it qualifies); the investigation found the evidence for one part (OM-A 2.1.b; OM-A 4.1.d via OM-D 3.1.a) and not the other, and `finalize` labelled the whole obligation not_found with no quotes. The baseline, under the same rule, merged C10 too and labelled it covered: the one false claim.
  - **V2** changes only the decomposition and labelling rules, identically in `assess_v2.md` and `baseline_v2.md`; the examples in the rule are deliberately not taken from the dataset. Both V1 prompts are unchanged. V2 splits C02 and C10 as the dataset does and keeps their evidence; it sometimes splits finer than the dataset (C08, C11: 3 obligations for 2), with correct labels and statuses.
  - **Decision (owner, 2026-12-11, A25):** production runs `assess_v2`, from the next deploy.
  - **Limitation:** on these small synthetic manuals one top-8 search reaches the evidence, so the dataset does not separate the agent from the baseline (equal quality; the baseline about 6× cheaper and 3.4× faster). The agent's advantage on long real manuals is not measured. 15 cases, one run each: 15/15 means no observed failure, not a measured 100%.
  - **M5 tracing fix verified:** no `anthropic.messages.create` span in the 60 eval traces; one generation per model call.

### M7 — Product flow: planning, runs, review, export
- **Build:** planning call (FR-4), run lifecycle and per-item jobs with progress (FR-5), matrix and finding detail endpoints (FR-6/7), review with audit log (FR-8), XLSX export (FR-9), item retry.
- **Owner:** planner prompt, run state transitions, review rules. **Delegated:** list/detail endpoints, export.
- **Done when:** API tests for state transitions, review log and idempotent finding upsert; planning recall measured on the planning dataset.
- **Agreed (owner, 2026-12-11, D1-D9):** Claude implements the Owner parts; the owner approves the planner prompt before the paid planning eval. Approval sends the final checklist in one call; the plan job carries the requirement library (size checked against the queue's real limit, 1 MiB); `POST /runs` with `requirement_ids` keeps starting at once; progress by polling; review rules and lifecycle as in `docs/api.md` (decisions A26). Clarifications: a rejected finding has no final status and is never shown as a conclusion, the XLSX included; valid transitions, one locking order, late and duplicate deliveries never overwrite a stored plan, an approved checklist or a finished item; queue failures stay recoverable; excluded items never affect completion; the planner is biased toward inclusion and its ids are checked against the library. The planning eval runs the planner in process over the two local `data/` files; only aggregate numbers are committed. If time runs short, it moves to M9 rather than delaying M8.
- **Files:** compliance-api `app/{runs,review,export}.py`, `app/findings.py` (item done, lock order), `app/retrieval/sections.py` (reviewer route), migration `0003_run_lifecycle`; ai-worker `worker/planning.py`, `prompts/plan_v1.md`, `prompts/plan_v2.md`, `worker/jobs.py` (`plan_run`, final-failure reports), `worker/api.py`; `evals/run_planning_eval.py`; tests `test_run_lifecycle.py`, `test_review.py`, `test_planning.py`.
- **Status: done (2026-12-11), merged (PR #19).** Built and tested: lifecycle, read endpoints, review with its log, export, item retry, the planning job and the final-failure reports (API 193 tests, worker 139). Prompt `plan_v1` approved (owner, 2026-12-11). **Planning eval, V1** (10 local requests, one run each, `claude-opus-5-5`): mean recall 96.7% (9/10 full), mean precision 35.7%, 9.3 included on average. Precision too low for the reviewer (owner, 2026-12-11): prompt `plan_v2` (three levels of relevance) got one comparison round: mean recall 96.7% (9/10 full), mean precision 69.2%, 5.0 included, recall counting suggestions 100%. **Production planner `plan_v2`** (decisions A27). The live end-to-end check through the planner is done through the frontend in M8 (owner, 2026-12-11).

### M8 — Frontend
- **Build:** login, documents, plan checklist, matrix, finding/evidence view, review, export; Hebrew RTL and mixed content.
- **Owner:** reviews UX and the API integration. **Delegated:** implementation.
- **Done when:** the full user flow works in the browser against the deployed system.
- **Agreed (owner, 2026-12-11):** English left-to-right UI with Hebrew content right to left per block; the JWT in an httpOnly cookie behind the frontend's `/api/*` proxy; only the frontend public (port 80); Node 22 (`.nvmrc`); HTTPS in M9 with CloudFront, so M8 is verified on AWS through SSM port forwarding (decisions R22, R16). Migration `0004` marks run items assessed before M7 as done and their finished runs as completed (owner approval 2026-12-11).
- **Files:** `frontend/` (Next.js 16 App Router: `src/app/api/**` proxy and auth routes, `src/proxy.ts` sign-in redirect, `src/app/health`, pages under `src/app/(app)/`, `Dockerfile`); `docker-compose.yml` / `docker-compose.local.yml` (frontend service, API on `127.0.0.1:8000`); `infra/ec2/deploy.sh` (frontend health), `.github/workflows/{ci,cd}.yaml` (frontend lint + build, third image), `infra/iam/*-policy.json` (ECR repository `aeroproof/frontend`); compliance-api migration `0004_backfill_finished_items`.
- **Status: built and verified locally (2026-12-11).** Every page and the whole flow checked in a browser against the local stack with synthetic data (the worker's part played through `/internal/*`): sign-in and sign-out, planning → checklist (suggestion ticked, Hebrew requirement added) → approve → progress, failed item and retry → matrix → finding with highlighted evidence and a dropped quote → review with its log → XLSX export; the production container on port 80; uploads over 10 MB stream through the proxy. Lint, type check and build pass; API 194 tests. **Open:** the ECR repository and the two IAM policy updates (AWS, owner approval), the deploy, and the full flow with the real planner and agent on AWS through the SSM tunnel.

### M9 — Hardening and demo readiness
- **Build:** failure paths end-to-end (retries, failed items, DLQ alarm in CloudWatch), scripted demo smoke test in CD, real manuals loaded on the deployed system (after HTTPS, decisions R16), spec in sync.
- **Owner:** failure-path verification, smoke test. **Delegated:** small fixes.
- **Done when:** the smoke test passes after deploy; a forced failure reaches the DLQ and raises the alarm; the demo scenario runs on the deployed system.

**Dependencies:** M0 → M1 → M2 → M3 → M5 → M6; M4 alongside M3 (needed by M5); M7 needs M5; M8 needs M7; M9 last. M6 runs as soon as M5 works, not at the end.
**If behind:** page refresh instead of live progress → CSV instead of XLSX → one repetition per eval configuration. The deployed end-to-end flow and the baseline comparison are kept.

## Real manuals
- **M0:** inspect a subset locally; shape the chunker from real numbering and reference patterns.
- **No de-identification (decisions D1, 2026-12-07):** the demo uses the original manuals. Never in Git: the operator's name, logo or verbatim manual text (test fixtures, eval results, quotes in docs). The two PDFs are not in the initial corpus.
- **M3:** small corpus for ingestion and retrieval checks; **M9:** larger corpus on the deployed system. External processing is authorized (D1).
- The controlled eval dataset (M4) stays separate and is the only basis for measured results.

## Review focus (likely to bite; each gets a test in its milestone)
1. Hebrew extraction: reversed word order, Hebrew list markers (א/ב), mixed-direction lines breaking section detection → chunker tests with real-pattern samples (M3).
2. Quote verification on Hebrew punctuation (gershayim `״` vs `"`, maqaf `־` vs `-`, nikud) failing correct quotes → normalization tests (M5).
3. Long ingestion exceeding the SQS visibility timeout → duplicate processing; must stay idempotent (M2/M3).
4. References to missing or ambiguous sections (`see 8.3` with several matches across manuals) → resolve returns not found or a defined choice, never an error (M3).
5. Embedding batch limits on a large manual (thousands of chunks) → batching and partial-failure handling (M3).
