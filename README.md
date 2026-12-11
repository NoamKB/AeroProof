# AeroProof

AeroProof checks an air operator's manuals against a library of regulatory requirements and produces
an evidence-linked compliance matrix. For each requirement, an AI agent searches the manuals and proposes
a finding. Code verifies every quote and derives the status. A human reviewer accepts, changes or rejects
every finding before anything is exported.

> **Decision support, not a compliance authority.** AeroProof never makes a compliance decision on its
> own. Every finding cites quoted manual text and is reviewed by a person. "No evidence found" means the
> agent found nothing within its search budget. It is not a confirmed gap.

## Overview

Air operators maintain long operations manuals (OM-A to OM-D, training, safety management) that must
satisfy aviation regulations. Today a compliance manager checks this by hand. For each regulation
paragraph, they find the manual sections that meet it and record them in a compliance matrix for the
authority. The work is slow, it repeats whenever a manual changes, and it often mixes Hebrew regulations
with Hebrew and English manuals.

AeroProof shortens the search for evidence while keeping every conclusion traceable. A conclusion links
to a fixed requirement record, a verified quote at an exact manual section path (for example
`OM-A 8.3.b`), the prompt version and model that produced it, and the reviewer's decision.

The system is deployed on AWS. Development and the demo use real operator manuals, authorized for
educational use. Those manuals are never stored in this repository: all evaluation data here is synthetic.

## Key Features

- **Fixed requirement library.** Requirements are imported from CSV or XLSX (`ref`, `topic`, `text`,
  Hebrew or English) as fixed records. The AI selects, decomposes and assesses requirements, but never
  defines them.
- **Structure-aware ingestion.** DOCX and text-based PDF manuals are processed asynchronously. Word's
  automatic numbering is rebuilt, so every chunk keeps its exact section path. That path is the basis for
  citations and cross-reference resolution.
- **Hybrid retrieval.** pgvector similarity search and PostgreSQL full-text search, merged by Reciprocal
  Rank Fusion, always across all manuals.
- **Requirement planning.** The user describes the check in plain language. One LLM call proposes the
  relevant requirements, with a reason for each, plus unticked suggestions. The user edits and approves
  the checklist.
- **Agentic RAG assessment.** A LangGraph agent runs for each requirement. It splits the requirement into
  obligations, then chooses its next step from what it has found so far: `search`, `read_section` (to
  check conditions and exceptions) or `follow_reference` (an explicit cross-reference, in the same manual
  or another). It makes at most 10 tool calls.
- **Evidence verification.** compliance-api checks that every quote appears in its cited chunk. A quote
  that fails is dropped, and its obligation becomes "not found".
- **Deterministic status.** The LLM labels each obligation `covered`, `contradicted` or `not_found`. Code
  derives the requirement's status from those labels.
- **Human review and audit log.** The reviewer can accept a finding, change its status with a note, or
  reject it with a note. Every action is logged, and the AI's original finding is never modified.
- **Compliance matrix export.** The matrix exports to XLSX, including the review state of every finding.
- **Traceability.** Each finding stores the model, the prompt version, the cited chunk IDs and its
  Langfuse trace ID.

| Status | Meaning (derived by code, not by the LLM) |
|---|---|
| Covered | Every obligation has verified evidence |
| Partial | Some obligations have evidence, none is contradicted |
| Possibly non-compliant | A verified quote contradicts an obligation (e.g., a 20-minute reserve where 30 are required) |
| No evidence found | No evidence found within the search budget; the reviewer decides |

## How It Works

```mermaid
flowchart TD
    A[Import requirement library<br/>CSV / XLSX] --> C
    B[Upload manuals<br/>DOCX / PDF] --> I[Ingestion job<br/>parse, chunk by section, embed, index]
    I --> C[Plain-language request]
    C --> P[Planning job<br/>one LLM call proposes requirements + reasons]
    P --> H1{{Reviewer edits and<br/>approves the checklist}}
    H1 --> S[One assessment job per requirement]
    S --> G[Agent: decompose into obligations,<br/>search / read_section / follow_reference, ≤ 10 calls]
    G --> V[compliance-api: verify quotes,<br/>derive status, store finding]
    V --> H2{{Reviewer accepts, changes<br/>or rejects each finding}}
    H2 --> X[Compliance matrix<br/>XLSX export]
```

1. **Ingestion.** The worker parses each manual and chunks it by section structure, one chunk per item
   such as `OM-A 8.3.b`. compliance-api embeds the chunks and indexes them for vector and keyword search.
2. **Planning.** A single structured LLM call over the whole requirement library proposes what to check,
   leaning toward inclusion. It is not an agent: the reviewer approves the result. This is the first human
   checkpoint.
3. **Assessment.** The agent investigates each requirement through compliance-api's internal endpoints. At
   the end it labels every obligation in one structured call over the whole investigation and posts a
   finding with quotes, a rationale and a suggested fix. compliance-api verifies the quotes and derives
   the status.
4. **Review and export.** The reviewer works through the matrix, opens each finding next to its
   highlighted evidence, and records a decision. This is the second human checkpoint. The reviewed matrix
   exports to XLSX.

Every slow step runs as a job on an SQS queue, so the UI never waits on an LLM. A failed job is retried
after 30 s, then 60 s. After the third attempt, the item is marked failed (the reviewer can retry it from
the UI) and the message moves to a dead-letter queue, which raises a CloudWatch alarm.

## System Architecture

```mermaid
flowchart LR
    U([Reviewer browser]) -->|HTTPS| CF

    subgraph AWS["AWS · eu-north-1"]
        CF[CloudFront]
        subgraph EC2["EC2 · Docker Compose"]
            FE[frontend<br/>Next.js]
            API[compliance-api<br/>FastAPI + retrieval module]
            W[ai-worker<br/>LangGraph agent]
        end
        RDS[(RDS PostgreSQL 16<br/>+ pgvector)]
        S3[(S3<br/>manuals)]
        Q[[SQS jobs]]
        DLQ[[SQS dead-letter queue]]
        CW[CloudWatch alarm]
    end

    CF -->|HTTP + secret origin header| FE
    FE -->|"/api/* · REST + JWT"| API
    API --> RDS
    API --> S3
    API -->|enqueue| Q
    Q --> W
    Q -.->|after 3 failed receives| DLQ
    DLQ -.-> CW
    W -->|"/internal/* tools and results · service token"| API
    W -.->|presigned URL download| S3

    W --> CL[Claude API<br/>planning + assessment]
    API --> OAI[OpenAI<br/>embeddings]
    W --> LF[Langfuse<br/>traces + scores]
```

| Service | Responsibility | Owns |
|---|---|---|
| frontend | Reviewer workspace: requirements, documents, plan checklist, matrix, evidence, review, export. English UI; Hebrew content right to left. Holds the JWT in an httpOnly cookie and forwards only `/api/*` | nothing |
| compliance-api | Auth, requirements, documents, runs, findings, review, export, quote verification, status derivation. The retrieval module is the only component that calls the embedding model | database, S3, queue producer |
| ai-worker | Stateless SQS consumer: parsing and chunking, the planning call, the assessment agent | nothing: reads and writes only through compliance-api |

**Design decisions behind the architecture** (full rationale in [docs/decisions.md](docs/decisions.md)):

- **AI proposes, the API decides.** The worker has no database or S3 credentials. It downloads files
  through short-lived presigned URLs and saves results through compliance-api, which verifies the quotes
  and computes the status (decisions R1, A5, A9).
- **A fixed requirement library, not regulation text read at run time.** This leaves the AI less room to
  miss, invent or alter a requirement. Every finding traces back to a stable record (A11).
- **Section-aware chunking instead of fixed-size windows.** A quote belongs to exactly one section path,
  which `read_section` and `follow_reference` rely on (A15, A17, A20).
- **Hybrid search with one multilingual embedding model.** Hebrew requirements can find English evidence,
  and full-text search catches exact aviation terms (A4, A8, A18).
- **A queue between the UI and every LLM call.** It provides retries, a dead-letter queue and idempotent
  job handling: a redelivered job never creates a duplicate finding (R3, R15, R21).
- **Only the frontend is public.** The browser never sees the API token, and `/internal/*` is never
  forwarded (R22, R23).

## Technology Stack

| Responsibility | Technology |
|---|---|
| API and business logic | Python 3.12, FastAPI, SQLAlchemy 2, Alembic, Pydantic, PyJWT |
| AI worker | LangGraph, LangChain Anthropic, Claude Opus 5.5 (`claude-opus-5-5`, configurable), python-docx, pypdf |
| Retrieval | PostgreSQL 16 + pgvector (HNSW, cosine), PostgreSQL full-text search, Reciprocal Rank Fusion, OpenAI `text-embedding-3-large` (1536 dimensions) |
| Frontend | Next.js 16 (App Router), React 19, TypeScript, Tailwind CSS 4, shadcn/ui |
| Messaging and storage | Amazon SQS with dead-letter queue, Amazon S3, Amazon RDS |
| Observability and evaluation | Langfuse (traces, sessions, scores), a custom evaluation harness in `evals/` |
| Delivery | Docker Compose, GitHub Actions, Amazon ECR, EC2, SSM (Run Command, Parameter Store, port forwarding), CloudFront, CloudWatch, IAM with GitHub OIDC |
| Tooling | uv, ruff, pytest, testcontainers, moto, ESLint |

## Quick Start

The local stack runs everything in Docker without an AWS account. PostgreSQL with pgvector replaces RDS,
moto stands in for S3 and SQS, and a deterministic fake embedder replaces OpenAI.

### Prerequisites

- Docker with Compose v2, and port 80 free on your machine
- For tests and frontend development: [uv](https://docs.astral.sh/uv/) (Python 3.12) and Node 22 (`.nvmrc`)
- For planning and assessment: an Anthropic API key. Ingestion, search, review and export work without one
- Optional: an OpenAI API key for real embeddings, and Langfuse keys for tracing

### Configuration

The local stack needs no `.env` file: [docker-compose.local.yml](docker-compose.local.yml) sets fake,
local-only credentials and a local reviewer account (`reviewer` / `aeroproof-dev`).
[.env.example](.env.example) is the production template only.

Put the optional keys in your shell before starting the stack:

```bash
export ANTHROPIC_API_KEY=...                            # planning and assessment
export EMBEDDINGS_FAKE=false OPENAI_API_KEY=...         # real embeddings instead of the fake embedder
export LANGFUSE_PUBLIC_KEY=... LANGFUSE_SECRET_KEY=...  # tracing; off when empty
```

### Run

```bash
dc() { docker compose -f docker-compose.yml -f docker-compose.local.yml "$@"; }   # shorthand

dc build                                                    # build the three images
dc up -d --wait db                                          # PostgreSQL + pgvector
dc run --rm --no-deps compliance-api alembic upgrade head   # create the schema
dc up -d                                                    # fake AWS, API, worker, frontend

curl -sS localhost:8000/health    # compliance-api
curl -sS localhost:8001/health    # ai-worker
```

Open http://localhost and sign in as `reviewer` / `aeroproof-dev`. To stop the stack, run `dc down`. It
keeps the local database; `dc down -v` deletes it as well.

### Try it with the synthetic evaluation data

```bash
uv run --project ai-worker python evals/m4_manuals.py /tmp/aeroproof-demo   # writes 3 synthetic DOCX manuals
```

In the UI:

1. Import [evals/datasets/requirements_m4.csv](evals/datasets/requirements_m4.csv), which holds 40
   requirements across 5 topics.
2. Upload `m4-om-a.docx`, `m4-om-c.docx` and `m4-om-d.docx` as OM-A, OM-C and OM-D. Each becomes `ready`
   within seconds.
3. Create a run from a plain-language request, for example about fuel planning.

Steps 1 and 2 work without any API key. Step 3 needs the Anthropic key.

More local workflows (API calls with a token, frontend hot reload, retrieval check, evaluation runs) are
in [docs/runbook.md §6](docs/runbook.md#6-local-stack-no-aws).

## Testing and AI Evaluation

### Automated tests

| Suite | What it covers | How |
|---|---|---|
| compliance-api (194 tests) | Endpoints, auth, structured errors, run lifecycle, review transitions and log, idempotent finding upsert, quote verification, status derivation, hybrid search, Reciprocal Rank Fusion, reference resolution, requirement import | pytest; a real PostgreSQL + pgvector container (testcontainers); S3 and SQS through moto; fake embedding vectors |
| ai-worker (140 tests) | DOCX/PDF parsing and chunking (Hebrew and English), agent loop bound, `follow_reference`, not-found, contradiction and schema-repair paths, planning, consumer retries and failure reports, tracing, eval metrics | pytest; a scripted fake chat model, no network |
| frontend (8 tests) | The API proxy's path validation (no route to `/internal/*`, no dot segments) | `node --test` |

```bash
(cd compliance-api && uv run pytest)        # needs Docker for the PostgreSQL container
(cd ai-worker && uv run pytest)
(cd frontend && npm ci && npm test)         # Node 22
```

CI runs the same suites on every pull request, along with lint, formatting checks, the frontend build
and the Docker image builds.

### Evaluation design

LLM quality is measured on a controlled, synthetic dataset, never on system output:

- **Dataset.** 40 requirements across 5 topics, 3 synthetic manuals with planted evidence, and 15
  assessment cases. The cases cover 5 covered, 4 partial, 3 possibly non-compliant and 3 no evidence
  found. Each is tagged as single section, spread across manuals, cross-reference, or condition or
  exception. Expected statuses and evidence sections were fixed when the dataset was written and approved
  by hand. Files: [evals/datasets/](evals/datasets/), [evals/m4_manuals.py](evals/m4_manuals.py).
- **Simple RAG baseline vs Agentic RAG.** The baseline is one hybrid search with the requirement text (top
  8) plus one LLM call. The agent is the full tool loop. Both use the same model, retrieval, output
  schema, quote verification and status rules. Both run through the real product path (queue, worker,
  API verification), so the comparison isolates the assessment step.
- **Prompt versioning.** Prompts are versioned files in
  [ai-worker/prompts/](ai-worker/prompts/) (`assess_v1`, `assess_v2`, `baseline_v1`, `baseline_v2`,
  `plan_v1`, `plan_v2`). A worker setting (`ASSESS_PROMPT_VERSION`, `PLAN_PROMPT_VERSION`) selects the
  version. It is stored on every finding and tagged on every Langfuse trace. V2 was written from failures
  read in the V1 traces, not decided in advance.

### Assessment results

The model is `claude-opus-5-5`. Each configuration ran once on the same 15 cases. The full per-case
results and confusion matrices are in [evals/results/m6_results.md](evals/results/m6_results.md).

| Metric | Simple RAG, V1 | Agent, V1 | Simple RAG, V2 | Agent, V2 (production) |
|---|---|---|---|---|
| Status accuracy | 14/15 | 13/15 | 15/15 | 15/15 |
| False claims of full compliance | 1 | 0 | 0 | 0 |
| Cases with missed evidence | 0 | 2 | 0 | 0 |
| Evidence completeness (mean) | 100% | 83% | 100% | 100% |
| Quote-verification rate | 100% | 100% | 100% | 100% |
| Latency per case, mean | 4.8 s | 17.4 s | 5.1 s | 17.3 s |
| Cost per case, mean (Langfuse estimate) | $0.022 | $0.136 | $0.023 | $0.135 |
| Model calls / tool calls per case | 1.0 / 1.0 | 6.1 / 5.1 | 1.0 / 1.0 | 6.0 / 4.8 |

**What the results show:**

- **The prompt change fixed a real failure.** In two cases, V1 merged two separately checkable duties
  into one obligation. The agent then labeled it not found and lost evidence it had already found. The
  baseline labeled one of those cases covered, a false claim of full compliance. V2 changed only the
  decomposition and labeling rules, identically for both configurations. Both then scored 15/15.
- **On this dataset, the agent did not outperform Simple RAG.** With V2, both reached the same accuracy
  and evidence completeness. The baseline cost about 1/6 as much and was about 3.4× faster. The synthetic
  manuals are small, so one top-8 search already reaches the evidence. The dataset therefore cannot show
  where single-shot retrieval falls short.
- **Why the agent is still the production default.** This is the owner's judgment, not a measured result
  (decisions A25). Real manuals are long, their evidence can sit beyond the top 8 results, and their
  cross-references must be followed. Switching to the baseline would be an architecture change whose risk
  on real manuals is unmeasured. Measuring it is the first item under future improvements.
- **Limits of the numbers.** These are 15 cases, run once each. A score of 15/15 means no observed
  failure, not a measured 100%. Costs are Langfuse estimates (tokens × model price), not billing data.
  Latency covers the assessment itself, without queue time.

### Planning and retrieval checks

- **Planner** (10 plain-language requests over a 45-requirement library, with expected requirements
  defined by hand). `plan_v1` reached a mean recall of 96.7% but a precision of only 35.7%, including
  9.3 requirements on average. `plan_v2` kept recall at 96.7%, raised precision to 69.2% and included
  5.0 on average. Counting its suggestions, recall was 100%. It cost about $0.05 per request. The requests
  are kept out of the repository, and only the aggregates are recorded ([decisions A27](docs/decisions.md)).
- **Retrieval.** On 11 synthetic queries: hit@5 11/11, MRR 0.91. On a small preliminary check with 10
  queries over the real corpus: hit@5 8/10, MRR 0.50. The real-corpus check exposed two retrieval
  limitations, listed below ([decisions D8b](docs/decisions.md#d8b--real-corpus-retrieval-findings-a4-a18)).

Running the evaluation makes paid LLM calls. The steps are in
[docs/runbook.md §6](docs/runbook.md#6-local-stack-no-aws).

## CI/CD and Deployment

**CI** ([.github/workflows/ci.yaml](.github/workflows/ci.yaml)) runs on every pull request to `main`:
ruff lint and format checks, the tests of both Python services, frontend lint, tests and build, and
the Docker image builds. A branch ruleset requires it to pass before merging.

**CD** ([.github/workflows/cd.yaml](.github/workflows/cd.yaml)) runs on every merge to `main`:

1. Assumes an AWS role through GitHub OIDC. No AWS keys are stored in GitHub, and the role trusts only
   `main` of this repository.
2. Builds the three images and pushes them to ECR, tagged with the commit SHA.
3. Starts the EC2 instance if it is stopped (the shared course account stops it on a schedule), then waits
   for the SSM agent.
4. Runs [infra/ec2/deploy.sh](infra/ec2/deploy.sh) over SSM Run Command, with no SSH and no open port 22.
   The script writes the configuration from SSM Parameter Store, pulls the images, runs database
   migrations, restarts the services, and checks that every service reports the new commit. It also
   checks that the origin rejects requests that bypass CloudFront, that a job passes through the queue,
   and that signed-in reads work.
5. Runs a public smoke test through CloudFront ([infra/smoke.sh](infra/smoke.sh)): HTTPS, security
   headers, authentication redirects, and that internal paths are unreachable.

There is no automatic rollback: a revert commit redeploys the previous version.

**AWS infrastructure** (`eu-north-1`). One EC2 instance runs the three containers with Docker Compose and
an IAM instance role, so no AWS keys are stored on the server. The other resources are a private RDS
PostgreSQL 16 database, a private S3 bucket, SQS with a dead-letter queue and a CloudWatch alarm, ECR, and
CloudFront. CloudFront serves HTTPS, with caching off and managed security headers. Only CloudFront
reaches the origin: the security group admits CloudFront's address range alone, and the frontend rejects
any request without CloudFront's secret header. All state lives in RDS and S3, so the instance can be
rebuilt from the images. Every resource was created with the AWS CLI and is documented with its commands
in [infra/README.md](infra/README.md).

## Known Limitations and Future Improvements

### Limitations

**Investigation completeness**
- The agent's advantage over Simple RAG is not demonstrated: the synthetic dataset does not separate
  them (see above).
- Each investigation is capped at 10 tool calls. Obligations still unlabeled at the cap become "not
  found", so a "No evidence found" status can reflect the budget rather than the manuals.
- Completeness also depends on the requirement library and the approved checklist. Nothing outside them
  is assessed.
- Equal-weight Reciprocal Rank Fusion can push a strong single-list match out of the top 5. This was
  observed once on the real corpus.
- Full-text search does not translate. A Hebrew query against English manuals relies on vector search
  alone, so the agent's prompt tells it to write search queries in English, the manuals' language.

**Cost efficiency**
- The agent costs about 6× as much as the baseline per requirement on the synthetic manuals ($0.135 vs
  $0.023). Real manuals return longer tool results, so costs there are higher.
- Prompt caching is not used: each agent turn resends the full history.
- The planner sends the whole requirement library in one call. That works for 45 requirements, but a much
  larger library would need a retrieval stage first.

**Inputs**
- A DOCX manual must use a Word numbered outline, or ingestion fails with `no_numbered_outline`.
- Scanned PDFs are not supported (no OCR), and PDFs are indexed page by page without section detection.
- Only one version of each manual type is supported at a time.

**Security and operations (accepted for the MVP)**
- Both containers share the EC2 instance role. The worker's lack of data access is enforced by code and
  configuration, not by IAM (decisions R11).
- The CloudFront → EC2 connection is plain HTTP inside AWS. Until it is encrypted, credentials and
  confidential manuals are sent only through an SSM tunnel (R23).
- There is a single reviewer account, defined in configuration, and a single EC2 instance.

### Future improvements (not implemented)

- **Measure the agent where it should matter.** Build an evaluation set with long, realistic manuals,
  evidence beyond the top search results and references that search misses, and run each configuration
  several times.
- **Lower assessment cost.** Add prompt caching. Possibly run the Simple RAG path first and escalate to
  the agent only when obligations remain unresolved, if the evaluation above supports it.
- **Retrieval tuning,** only if that evaluation shows the misses: weighted fusion or a reranker.
- **Product features beyond the MVP:** amendment drafting for gaps, re-checking findings after a manual
  revision, a reviewer search screen, and regulatory change monitoring.
- **Hardening:** separate IAM roles per service, and a custom domain with TLS to the origin.

## Documentation

| Document | Contents |
|---|---|
| [docs/spec.md](docs/spec.md) | Requirements, scope, AI pipeline, data model, cloud architecture, test plan |
| [docs/decisions.md](docs/decisions.md) | Engineering decisions with rationale and alternatives considered |
| [docs/api.md](docs/api.md) | compliance-api endpoint contract: paths, auth, errors, status rules |
| [docs/implementation-plan.md](docs/implementation-plan.md) | Milestones, acceptance criteria and how each was verified |
| [docs/runbook.md](docs/runbook.md) | Health checks, redeploy, known problems, local stack, evaluation runs |
| [infra/README.md](infra/README.md) | Every AWS resource, its configuration and the commands that created it |
| [evals/results/m6_results.md](evals/results/m6_results.md) | Full assessment evaluation results |
