# AeroProof — AI-Powered Aviation Compliance

## Project Overview

AeroProof is an aviation compliance assessment platform that uses Agentic RAG to evaluate company manuals against a structured library of regulatory requirements.

The assessment agent investigates documents, retrieves evidence, follows cross-references, and identifies potential compliance gaps. The system validates quoted evidence, derives compliance statuses deterministically, and produces an evidence-linked compliance matrix for human review.

AeroProof is a decision-support system, not an autonomous compliance authority.

## Project Documentation

- `docs/spec.md` — System requirements, scope, and architecture.
- `docs/decisions.md` — Engineering decisions and their rationale.
- `docs/api.md` — compliance-api endpoint contract (paths, auth, errors, status rules).
- `docs/implementation-plan.md` — Implementation milestones and acceptance criteria.
- `docs/runbook.md` — Health checks, redeploy, known problems, before-demo checklist. Update it when a milestone adds something to check.

Treat these documents as the source of truth. Do not introduce architectural changes or expand the scope without discussing them with the owner.

## Repository Layout

- `compliance-api/` — FastAPI service (`app/`), Alembic migrations (`migrations/`), tests. Owns the DB, S3/SQS access, quote verification and status derivation.
- `ai-worker/` — SQS consumer and agent (`worker/`), versioned prompts (`prompts/*_vN.md`), tests.
- `frontend/` — Next.js app. Read `frontend/AGENTS.md` before changing it: this Next.js version differs from older ones.
- `evals/` — synthetic eval datasets, eval scripts and committed aggregate results.
- `infra/` — hand-made AWS resources (`infra/README.md`), local fake-AWS setup, smoke test.
- `data/` — real manuals and private outputs; git-ignored (see Hard Rules).

## Commands

Python 3.12 with `uv` (one project per service); Node 22 (`.nvmrc`); shared `ruff.toml` at the root. CI (`.github/workflows/ci.yaml`) runs the checks below on every PR to `main`; run them before calling a change done.

```bash
# Per Python service: run inside compliance-api/ or ai-worker/
uv sync
uv run ruff check . && uv run ruff format --check .
uv run pytest

# Frontend: run inside frontend/
npm ci && npm run lint && npm test && npm run build
```

Local stack (Postgres + pgvector, moto for fake S3/SQS, all three services): see `docs/runbook.md` §6. Eval commands: runbook §6 and the scripts in `evals/` (they run with `uv run --project ai-worker` or `--project compliance-api`; some make paid LLM calls).

Deployment: every push to `main` (a merged PR) deploys to AWS through `.github/workflows/cd.yaml`.

## Development Approach

AI-Augmented Backend Engineering course project: the goal is a working system and deep understanding.

Follow "How we work" in `docs/implementation-plan.md`, milestone by milestone:
- Parts marked *Owner*: mentor only — concepts, hints, review. No full solutions unless asked.
- Parts marked *Delegated*: implement against the interfaces agreed in the milestone brief.

The target is a working, impressive end-to-end demo by the deadline (2026-12-12), not production-grade coverage. Prefer simple, readable solutions and avoid speculative features. Do not add handling for every conceivable edge case: handle the ones named in the spec and in the plan's "Review focus"; raise any other only if it could plausibly break the demo or the evaluation, and let the owner decide.

Back decisions with tests and the controlled eval dataset (M4), the only basis for measured results.

## Hard Rules

- Real manuals never go in Git (`data/` is ignored). Do not open files in `data/` unless the owner explicitly authorizes it.
- Nothing committed to Git may contain the operator's name, logo or verbatim manual text: no test fixtures, eval results or quotes in docs taken from the real manuals (the eval dataset is synthetic). The deployed demo, its exports and screenshots may use the original manuals without de-identification (owner decision 2026-12-07, decisions.md D1).
- Status derivation and quote verification live in compliance-api, never in the LLM.
- ai-worker has no DB or AWS data credentials; it talks to compliance-api over HTTP.
- Architecture or scope changes: discuss first; if approved, update `spec.md` (and `decisions.md`) in the same PR.

## Git Workflow

- Never work on `main`. If the current branch is `main`, stop and ask for a task branch before editing any file.
- One branch per task, created from an up-to-date `main` (`git switch main`, `git pull`, `git switch -c <type>/<short-name>`, e.g. `feat/m3-chunker`, `docs/claude-md`).
- When the task is done: add, commit, push the branch, open a PR, then return to `main`. Pull `main` again before the next branch so it includes merged work.
- No git worktrees.
- The owner runs git commands. Claude runs them only when explicitly asked for that task.
- Small, clear commits. No AI attribution in commits or PRs.