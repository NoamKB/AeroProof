# ReguAir

*Formerly AeroProof: the repository, AWS resources and database keep that name.*

AI-assisted compliance assessment for aviation operators. ReguAir checks an operator's manuals (OM-A…D, SMS,
training) against a library of regulatory requirements and produces an **evidence-linked compliance matrix**:
for each requirement, a status, verified quotes from the manuals, the agent's rationale and a suggested fix.

It is decision support, not a compliance authority: the AI proposes, compliance-api verifies the quotes and
computes the status, and a person reviews every finding.

**Live demo:** https://reguair.com (sign-in required)

## How it works

1. **Ingest:** upload manuals (PDF/DOCX). They are parsed, split by section (`OM-A 8.1.e`), embedded and
   indexed for hybrid search (pgvector + Postgres full-text).
2. **Plan:** describe what to check in plain language ("check night operations and NVG"). One LLM call proposes
   the relevant requirements with reasons; the reviewer edits and approves the checklist.
3. **Assess:** for each requirement, a LangGraph agent splits it into obligations, then searches the manuals,
   reads whole sections and follows cross-references (at most 10 tool calls), and labels each obligation
   covered, contradicted or not found, with quotes.
4. **Verify and decide (no LLM):** compliance-api drops any quote that is not in its cited section and derives
   the status: **Covered**, **Partial**, **Possibly non-compliant** or **No evidence found**.
5. **Review and export:** the reviewer accepts, changes or rejects each finding (every action is logged) and
   exports the matrix to XLSX.

## Architecture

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

| Service | Role |
|---|---|
| `frontend/` | Reviewer workspace: documents, plan checklist, matrix, evidence, review, export |
| `compliance-api/` | Auth, requirements, documents, runs, findings, review, export; hybrid retrieval; quote verification and status derivation |
| `ai-worker/` | Stateless SQS consumer: parsing and chunking, planning, the assessment agent. No database or AWS data credentials: it works only through compliance-api |

Every slow step goes through SQS, so the UI never waits on an LLM. Deployed on AWS (EC2 with Docker Compose,
RDS, S3, SQS, CloudFront) with CI/CD from GitHub Actions through OIDC. Every LLM and tool call is traced in
Langfuse.

## Evaluation

Measured on a controlled synthetic dataset (15 assessment cases: covered, partial, possibly non-compliant and
no evidence; single section, spread across manuals, cross-reference, condition or exception), Claude Opus 5.5,
one run per configuration:

| | Simple RAG baseline (v2) | Agent (`assess_v2`) |
|---|---|---|
| Status accuracy | 15/15 | 15/15 |
| False claims of full compliance | 0 | 0 |
| Evidence completeness | 100% | 100% |
| Quotes verified | 23/23 | 24/24 |
| Latency per case | 5.1 s | 17.3 s |
| Cost per case | $0.023 | $0.135 ($0.097 with prompt caching) |

On these short synthetic manuals one search already reaches the evidence, so the dataset does not separate the
agent from the baseline; the agent's advantage on long real manuals is not measured. Fifteen cases, one run
each: 15/15 means no observed failure, not a measured 100%. Full results, per case and per type:
[`evals/results/m6_results.md`](evals/results/m6_results.md).

## Run locally

Requires Docker, [uv](https://docs.astral.sh/uv/) and Node 22. Locally, AWS is replaced by moto and
embeddings by a fake (no network, no cost).

```bash
dc() { docker compose -f docker-compose.yml -f docker-compose.local.yml "$@"; }

dc build
dc up -d --wait db
dc run --rm --no-deps compliance-api alembic upgrade head
dc up -d
# UI: http://localhost  (local account: reviewer / aeroproof-dev)
```

Tests:

```bash
(cd compliance-api && uv run pytest)
(cd ai-worker && uv run pytest)
(cd frontend && npm test && npm run lint && npm run build)
```

Synthetic manuals, the evaluation stack and real-model runs: [`docs/runbook.md`](docs/runbook.md) §6.

## Documentation

| Document | Contents |
|---|---|
| [`docs/spec.md`](docs/spec.md) | Requirements, scope, architecture, AI pipeline and guardrails |
| [`docs/decisions.md`](docs/decisions.md) | Engineering decisions and their rationale |
| [`docs/api.md`](docs/api.md) | compliance-api endpoint contract |
| [`docs/implementation-plan.md`](docs/implementation-plan.md) | Milestones, acceptance criteria and their results |
| [`docs/runbook.md`](docs/runbook.md) | Health checks, redeploy, known problems, demo checklist |
| [`infra/README.md`](infra/README.md) | How each AWS resource was built and verified |

## Data

The operator's real manuals are not in this repository (`data/` is ignored), and nothing committed contains
their text. The evaluation dataset and its manuals are synthetic.
