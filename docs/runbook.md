# AeroProof — Runbook

How to check that the deployed system works, how to fix the common problems, and what to do before a demo.
Updated at the end of every milestone. How each AWS resource was built and verified: `infra/README.md`.

**Before you start:** the AWS CLI is logged in to the course account, `gh` is logged in to GitHub, and every
command below runs in a terminal where you first ran:

```bash
export AWS_REGION=eu-north-1   # all AeroProof resources are in Stockholm
```

| What | Value |
|---|---|
| Public URL | `https://reguair.com` (also `www.reguair.com`; CloudFront, decisions R23, R24). The distribution's own address `https://djlguxf66f5bg.cloudfront.net` still works. The Elastic IP `13.53.103.7` no longer answers from the internet |
| SSM tunnel UI | `http://localhost:3080` after opening the tunnel (§7): operator checks; not required for sign-in or the real manuals since R24 |
| EC2 instance | `i-09dcdf81daba8fa24` (`aeroproof-app`) |
| Database | RDS `aeroproof-db` |
| Queues | `aeroproof-jobs`, dead-letter queue `aeroproof-jobs-dlq` |

---

## 1. Quick health check (1 minute)

**1a. Does the app answer?** No AWS login needed.

```bash
curl -i --max-time 10 https://reguair.com/health   # CloudFront → frontend → API health
```

- **Good:** `{"status":"ok","service":"compliance-api","version":"<commit sha>","db":"ok"}`. The frontend (port 80,
  since M8) runs and reaches the API, and the API reached the database.
- **`502` with `api_unreachable`:** the frontend runs but the API does not answer: 2b (`docker compose ps`, API logs).
- **`504` / `502` from CloudFront** (an HTML error page): CloudFront cannot reach the server, almost certainly
  stopped (see section 4). Go to section 3.
- **`403` with `forbidden`** (JSON): the frontend did not get CloudFront's origin header: the secret in
  `/aeroproof/prod/env` and in the distribution differ (`infra/README.md`, CloudFront, "Changing the secret").
- **`503` with `db_unavailable`:** the API runs but cannot reach the database. Check the RDS status in section 2.

**1b. Is it running the latest version?**

```bash
git fetch                    # download the latest commits from GitHub (changes no files)
git rev-parse origin/main    # print the full SHA of the newest commit on main
```

- **Good:** the same SHA as `version` in 1a.
- **Different:** the last deploy did not finish. Check 1c.

**1c. Did the last deploys succeed?**

```bash
gh run list -R NoamKB/AeroProof --workflow cd.yaml -L 3   # the last 3 CD runs with their result
gh run view <run-id> -R NoamKB/AeroProof --log-failed     # only for a failed run: the log of the failed step
```

- **Good:** the newest line says `completed  success`.

---

## 2. Deeper checks (when section 1 shows a problem)

**2a. AWS resource state.** Each command reads a status and changes nothing.

```bash
# Is the server on?                                  Good: running
aws ec2 describe-instances --instance-ids i-09dcdf81daba8fa24 \
  --query 'Reservations[0].Instances[0].State.Name' --output text

# Is the database on?                                Good: available
aws rds describe-db-instances --db-instance-identifier aeroproof-db \
  --query 'DBInstances[0].DBInstanceStatus' --output text

# Can AWS send commands to the server (SSM agent)?   Good: Online   (None = server off or agent not connected yet)
aws ssm describe-instance-information --filters Key=InstanceIds,Values=i-09dcdf81daba8fa24 \
  --query 'InstanceInformationList[0].PingStatus' --output text

# Did any job fail 3 times?                          Good: 0
DLQ_URL=$(aws sqs get-queue-url --queue-name aeroproof-jobs-dlq --query QueueUrl --output text)
aws sqs get-queue-attributes --queue-url "$DLQ_URL" \
  --attribute-names ApproximateNumberOfMessages --query Attributes.ApproximateNumberOfMessages --output text

# The same, as the alarm sees it (state only, no notification). Good: OK
aws cloudwatch describe-alarms --alarm-names aeroproof-dlq-not-empty --query 'MetricAlarms[0].StateValue' --output text
```

**2b. Inside the server.** The server has no SSH. AWS Systems Manager (SSM) runs commands on it for us. This runs
three read-only commands there: the container list, the worker's health, and the worker's last 20 log lines.
It needs the server `running` and SSM `Online`.

```bash
CMD_ID=$(aws ssm send-command --instance-ids i-09dcdf81daba8fa24 --document-name AWS-RunShellScript \
  --parameters 'commands=["cd /opt/aeroproof && docker compose ps","curl -fsS http://127.0.0.1:8001/health","cd /opt/aeroproof && docker compose logs --tail 20 ai-worker"]' \
  --query Command.CommandId --output text)                                   # send; keep the command id
aws ssm wait command-executed --command-id "$CMD_ID" --instance-id i-09dcdf81daba8fa24   # wait until it finishes
aws ssm get-command-invocation --command-id "$CMD_ID" --instance-id i-09dcdf81daba8fa24 \
  --query StandardOutputContent --output text                               # print what it printed
```

- **Good:** both containers `Up`; the worker answers `{"status":"ok",...}` with the same version; no `job failed`
  lines in the log.
- **Warning:** every administrator of the shared AWS account can read SSM output. Never print `.env` or a secret
  this way.

---

## 3. Fix most problems: redeploy

```bash
gh workflow run cd.yaml -R NoamKB/AeroProof --ref main   # start the CD workflow by hand, on main
gh run watch -R NoamKB/AeroProof              # pick the run and follow it live until it ends
```

CD starts the server if it is stopped, waits for SSM, deploys `main` (on the server: every service on the new
commit, the public frontend refuses requests without CloudFront's header, a ping job through the queue, signed-in
reads of documents, requirements and runs through the UI proxy), then runs the public smoke test
`infra/smoke.sh` through CloudFront. It takes about 2 minutes. Green means the deployment and both smoke checks passed.

The public smoke test by hand (no AWS login, no password; prints one line per check):

```bash
bash infra/smoke.sh https://reguair.com "$(git rev-parse origin/main)" http://13.53.103.7
```

---

## 4. Known problems

| What you see | Why | What to do |
|---|---|---|
| `curl` times out; EC2 `stopped` | The course budget keeper stops servers at **01:00, 08:00 and 16:00** (Israel time) | Section 3 |
| `503 db_unavailable` | Database not `available` | 2a. If RDS is `stopped`: `aws rds start-db-instance --db-instance-identifier aeroproof-db` (takes several minutes), then 1a |
| Old `version` in 1a | The last CD run failed or never ran | 1c, read the failed step, fix, redeploy |
| DLQ above 0 | A job failed 3 times | 2b to read the error. Look at the message before deleting it |
| Document stays `processing`, its job in the DLQ, worker log `could not report the failure` | The job's last attempt failed and the API was unreachable to record it. Since R20 the worker polls only while the API is ready, so this needs the API to fail *during* a job | Mark only that document `failed` through the status endpoint (an allowed step), from inside the worker container with SSM 2b: `python -c "import os, httpx2; print(httpx2.put('http://compliance-api:8000/internal/documents/<id>/status', headers={'Authorization': 'Bearer ' + os.environ['SERVICE_TOKEN']}, json={'status': 'failed', 'error_code': 'api_unreachable'}).json()['status'])"`. Upload the same file again (§7): a `failed` document is reset to `queued` with a new job. Once it is `ready`, delete only its message from the DLQ |
| OpenAI `429 You have no credits remaining` in the API log; worker log `503 ... embeddings_unavailable`; after 3 attempts the document is `failed` with `error_code: api_error` | The OpenAI account is out of credits (the key itself is accepted) | Add credits (and keep the monthly limit, R10); recover the documents as in the row above if their jobs used all 3 attempts |
| Worker log `ANTHROPIC_API_KEY is not set` (`model_not_configured`); run items get no finding | The worker started without the Anthropic key | Locally: start the worker from a shell that has the key (§6 "M5 real run"). On AWS: add the key to `/aeroproof/prod/env` (`infra/README.md`) and redeploy (§3). The job is retried (R15), so a fix within about a minute saves it |
| Worker log `job failed ... retryable=False` with `invalid_model_output` | The model's structured output was still invalid after the one repair attempt; the message was deleted, not retried (decisions R21) | Open the trace (`trace_id` in the log line before) to see the output. Until M7 the run item stays `queued`: create a new run for that requirement once the cause is fixed |
| Worker log `LANGFUSE_PUBLIC_KEY or LANGFUSE_SECRET_KEY not set; agent runs untraced` | No Langfuse keys in the worker | Findings are still saved, without `trace_id`. Set both keys and recreate the worker |
| Worker log `401` from Langfuse; no traces | The Langfuse keys were exported with literal quotation marks (`export LANGFUSE_SECRET_KEY="'sk-...'"`) or for the wrong region (`LANGFUSE_HOST`) | Export the bare values, check the host of your project, recreate the worker |
| Worker restarts; log `ValidationError` for `langfuse_tracing_environment` | `LANGFUSE_TRACING_ENVIRONMENT` is not `development`, `production` or `evaluation` (decisions A23) | Fix the value in your shell (locally) or in `deploy.sh` (AWS), recreate the worker |
| Trace or session totals show twice the tokens and cost; each model call has a child `anthropic.messages.create` | The Anthropic SDK's own OpenTelemetry span is on: the worker was started without `ANTHROPIC_OPEN_TELEMETRY: "false"` (in `docker-compose.yml` since 2026-12-11), or the traces are older (M5 run 3) | Recreate the worker from the current `docker-compose.yml`. For older traces, count only the `ChatAnthropic` generations |
| Langfuse trace shows tokens but no cost | Langfuse has no price for the model name (e.g. `claude-opus-5-5`) | Add the model with the current Anthropic prices in Langfuse (Settings → Models); costs apply to new traces |
| SSM `None` right after a start | The agent needs about a minute to connect | Wait, then repeat 2a |
| CD fails with `ORIGIN_VERIFY_SECRET missing` | The key is not in `/aeroproof/prod/env` | Add it with the same value as the distribution's origin header (`infra/README.md`, CloudFront) |
| Alarm `aeroproof-dlq-not-empty` in `ALARM` | A message is in the DLQ | The DLQ row above; once the message is handled and deleted, the alarm returns to `OK` within a few minutes |
| Local containers restart with `PermissionError` on `/srv/app/...` | Files in your checkout are owner-only (`-rw-------`): `git pull` ran in a shell with `umask 077` (the SSM key procedure in `infra/README.md` sets it). The image keeps the mode, and its user cannot read them | `find . -type f -perm 600 -not -path "*/.venv/*" -not -path "./.git/*" -exec chmod go+r {} +`, then `dc build`. CI and CD build from a fresh checkout and are not affected |

The budget keeper also **terminates** a server that has been stopped for 15 days. Any deploy starts it, so this
matters only if nothing deploys for two weeks.

---

## 5. Before a demo

1. **The day before:** 1b and 1c pass. `main` holds the version you want to show.
2. **About 30 minutes before**, after the budget keeper's last stop (demo at 17:00 → after 16:00): run section 3
   and wait for green (it includes both smoke tests).
3. Run the public smoke test (§3) and the DLQ and alarm checks in 2a (0, `OK`).
4. The demo runs on `https://reguair.com`: sign in with the reviewer password, real manuals included (decisions
   R24; the CloudFront → EC2 leg is still plain HTTP inside AWS, accepted by the owner).

---

## 6. Local stack (no AWS)

```bash
dc() { docker compose -f docker-compose.yml -f docker-compose.local.yml "$@"; }  # shorthand

dc build                                                        # build the three images
dc up -d --wait db                                              # start Postgres + pgvector first
dc run --rm --no-deps compliance-api alembic upgrade head       # create / update the tables
dc up -d                                                        # moto, the API, the worker and the frontend

curl -sS localhost:8000/health   # API
curl -sS localhost:8001/health   # worker
curl -sS localhost/health        # frontend (forwards the API's); the UI is http://localhost

# Log in (local fake account: reviewer / aeroproof-dev) and keep the token for the next calls
TOKEN=$(curl -sS -X POST localhost:8000/auth/login -H 'Content-Type: application/json' \
  -d '{"username":"reviewer","password":"aeroproof-dev"}' | python3 -c 'import sys,json; print(json.load(sys.stdin)["access_token"])')
curl -sS -H "Authorization: Bearer $TOKEN" localhost:8000/documents

dc logs -f ai-worker   # follow the worker (Ctrl-C to stop following)

# Frontend while editing it (hot reload, Node 22 from .nvmrc): http://localhost:3000, against the API above
cd frontend && nvm use && npm install && API_URL=http://localhost:8000 npm run dev

# M3: ingest the two synthetic manuals and check retrieval
uv run --project ai-worker python evals/synthetic_manuals.py /tmp/aeroproof-synthetic
curl -sS -H "Authorization: Bearer $TOKEN" -F file=@/tmp/aeroproof-synthetic/synthetic-om-a.docx -F doc_type=OM-A localhost:8000/documents
curl -sS -H "Authorization: Bearer $TOKEN" -F file=@/tmp/aeroproof-synthetic/synthetic-om-d.docx -F doc_type=OM-D localhost:8000/documents
curl -sS -H "Authorization: Bearer $TOKEN" localhost:8000/documents        # a few seconds later: both ready
API_BASE_URL=http://localhost:8000 SERVICE_TOKEN=local-dev-service-token \
  uv run --project ai-worker python evals/retrieval_check.py evals/datasets/retrieval_synthetic.json

# Stop everything. The local database is kept; adding -v would delete it too
dc down
```

**Embeddings are fake locally** (word hashing: no network, no cost; decisions R19), so the retrieval check
above tests the pipeline, not retrieval quality. For real embeddings, start the stack from a shell that has the
key, then re-ingest (a new database or new files; the same file again is a 409):

```bash
read -s "OPENAI_API_KEY?OpenAI API key: "; echo; export OPENAI_API_KEY   # zsh; not echoed, not in history
EMBEDDINGS_FAKE=false dc up -d compliance-api                           # recreated with the real key
```

**M4 evaluation dataset** (decisions D2, D3): generate the synthetic manuals, validate, then ingest them on
a separate local stack (`-p aeroproof-m4`, its own database; stop the main stack first, the ports are the same):

```bash
uv run --project ai-worker python evals/m4_manuals.py /tmp/aeroproof-m4 --paths /tmp/aeroproof-m4/paths.json
uv run --project compliance-api python evals/eval_dataset.py --requirements evals/datasets/requirements_m4.csv \
  --cases evals/datasets/assessment_cases.json --manual-paths /tmp/aeroproof-m4/paths.json \
  --planning data/planning_requests.json --planning-library data/requirements/ifr_library.csv   # expect: valid
```

**M5 real run** (the agent with the real model on the M4 stack; it spends Anthropic tokens). Recreate only the
worker, from a shell that has the keys, so it gets them; the API keeps its fake embeddings (the stored vectors
are fake too). Then run three cases (one per path: single section, exception, cross-reference):

```bash
m4() { docker compose -p aeroproof-m4 -f docker-compose.yml -f docker-compose.local.yml "$@"; }
read -s "ANTHROPIC_API_KEY?Anthropic API key: "; echo; export ANTHROPIC_API_KEY      # not echoed
read -s "LANGFUSE_SECRET_KEY?Langfuse secret key: "; echo; export LANGFUSE_SECRET_KEY
export LANGFUSE_PUBLIC_KEY=pk-lf-...  LANGFUSE_HOST=https://cloud.langfuse.com   # your project's region
m4 up -d --build ai-worker
uv run --project ai-worker python evals/m5_real_run.py C01 C03 C04   # waits for the 3 findings
m4 logs ai-worker | grep -E "finding saved|job failed"
```

Each case prints the expected and the derived status, every obligation's proposed → verified label with quotes kept
and dropped, and the Langfuse trace id. In Langfuse, the run is a session (`development-run-<id>`, environment
`development`; M5's run 3 is `run-3`, from before environments); each trace shows the
decompose call, the agent turns with their tool calls, the finalize call, tokens and latency.

**Langfuse environments** (decisions A23): local traces are `development` by default, AWS traces `production`
(set by `deploy.sh`). M6 evaluation runs use `evaluation`: `export LANGFUSE_TRACING_ENVIRONMENT=evaluation`
before `m4 up -d ai-worker`. Filter by environment in Langfuse; the session id carries it too.

**M6 evaluation** (decisions A24; spends Anthropic tokens, about $1.5 per agent configuration and $0.5
for the baseline). A separate stack `-p aeroproof-m6` with **real embeddings**; stop the M4 stack first (same
ports; `stop` keeps its database). Every command from the repo root, in one shell that has the keys:

```bash
m4() { docker compose -p aeroproof-m4 -f docker-compose.yml -f docker-compose.local.yml "$@"; }
m6() { docker compose -p aeroproof-m6 -f docker-compose.yml -f docker-compose.local.yml "$@"; }
m4 stop
read -s "OPENAI_API_KEY?OpenAI API key: "; echo; export OPENAI_API_KEY
read -s "ANTHROPIC_API_KEY?Anthropic API key: "; echo; export ANTHROPIC_API_KEY
read -s "LANGFUSE_SECRET_KEY?Langfuse secret key: "; echo; export LANGFUSE_SECRET_KEY
export LANGFUSE_PUBLIC_KEY=pk-lf-...  LANGFUSE_HOST=https://cloud.langfuse.com
export EMBEDDINGS_FAKE=false LANGFUSE_TRACING_ENVIRONMENT=evaluation

m6 build
m6 up -d --wait db
m6 run --rm --no-deps compliance-api alembic upgrade head
ASSESS_PROMPT_VERSION=baseline_v1 m6 up -d
uv run --project ai-worker python evals/m4_manuals.py /tmp/aeroproof-m4
uv run --project ai-worker python evals/run_eval.py setup --manuals /tmp/aeroproof-m4   # 3 manuals ready

uv run --project ai-worker python evals/run_eval.py run --config baseline_v1
ASSESS_PROMPT_VERSION=assess_v1 m6 up -d ai-worker      # recreated with the other configuration
uv run --project ai-worker python evals/run_eval.py run --config assess_v1
ASSESS_PROMPT_VERSION=baseline_v2 m6 up -d ai-worker
uv run --project ai-worker python evals/run_eval.py run --config baseline_v2
ASSESS_PROMPT_VERSION=assess_v2 m6 up -d ai-worker
uv run --project ai-worker python evals/run_eval.py run --config assess_v2
uv run --project ai-worker python evals/run_eval.py report     # evals/results/m6_results.md
```

Run the key lines one at a time: pasted together, each `read -s` takes the next pasted line as its key. Wait
for `curl -s -o /dev/null -w '%{http_code}\n' http://localhost:8000/health` to print `200` before `setup`
(a connection reset means the API is still starting). After a prompt file changes, `m6 build ai-worker`
first: the prompts are copied into the image. Without `ASSESS_PROMPT_VERSION` the worker runs the production
default, `assess_v2` (decisions A25).

`run` first checks the stack (the worker's `ASSESS_PROMPT_VERSION` equals `--config`, environment `evaluation`,
SDK spans off; the API's real embeddings) and stops before spending anything if one is wrong. It then waits for the
15 findings, reads each trace's latency, cost and calls from Langfuse, adds the scores `status_correct`,
`evidence_completeness` and `quote_verification_rate` to the traces, and writes `evals/results/m6_<config>.json`.
Each configuration is one Langfuse session, `evaluation-run-<id>`. A missing finding means a failed job: see
`m6 logs ai-worker`. Afterwards `m6 stop` (`m6 down -v` deletes this stack's database).

**M7 planning eval** (decisions D3, M7 D7; about $1, one model call per request). No stack: it runs the
worker's planner in this process over the local `data/requirements/ifr_library.csv` and
`data/planning_requests.json`. In a shell with the Anthropic and Langfuse keys (entered as above, one line at a time):

```bash
export LANGFUSE_TRACING_ENVIRONMENT=evaluation
uv run --project ai-worker python evals/run_planning_eval.py --check   # free: sizes, and what is sent
uv run --project ai-worker python evals/run_planning_eval.py           # paid, plan_v2 (the default, A27)
PLAN_PROMPT_VERSION=plan_v1 uv run --project ai-worker python evals/run_planning_eval.py   # paid, plan_v1
```

Each call sends the planner prompt, the request and every library row to Anthropic, and to Langfuse (session
`evaluation-planning-<time>`, tagged with the prompt version). Per-request results go to
`data/planning_eval_results_<version>.json` (local, git-ignored; the first V1 run wrote `planning_eval_results.json`).
Commit only the printed aggregate (recall, precision, recall with suggestions, included and suggested counts), never
request text or requirement references. The script turns the Anthropic SDK's own spans off as the worker does (A23).

Real manuals on the local stack only (decisions D1, R16): upload them from `data/` the same way; the real-corpus
queries stay in `data/` (decisions D8).

Tests, the same as CI runs them. Run each line from the repo root. use (command) for a subshell:

```bash
(cd compliance-api && uv run pytest)   # API tests
(cd ai-worker && uv run pytest)        # worker tests
```

---

## 7. Authenticated testing on AWS (through an SSM tunnel)

Since M9 the public address is HTTPS through CloudFront, but the CloudFront → server leg is plain HTTP inside AWS.
Until 2026-12-14 the real password and the real manuals went only through an SSM tunnel (R23); since R24 the public
domain is allowed for both, and the tunnel remains for operator checks and when the public path is down. An SSM tunnel
forwards a port on your Mac to a port on the server, inside the encrypted SSM connection. On the server, the
tunnel UI is a second frontend on `127.0.0.1:3080` (no CloudFront check, no `Secure` cookie: the browser talks to
`http://localhost`); the API listens on `127.0.0.1:8000` (decisions R22, R23). To run an assessment on AWS before M7 without the
password, see "Assessment on AWS" at the end of this section (an operator-only check, owner decision 2026-12-11).

**Once:** install the Session Manager plugin, which the tunnel needs.

```bash
brew install --cask session-manager-plugin
session-manager-plugin --version
```

**The UI:** open this tunnel, leave it open, then browse to `http://localhost:3080` and sign in. Everything
in the browser (sign-in, uploads, reviews, export) goes through the tunnel. (Until M9 the server port was 80; that
port now refuses requests that do not come through CloudFront.)

```bash
aws ssm start-session --target i-09dcdf81daba8fa24 \
  --document-name AWS-StartPortForwardingSession \
  --parameters '{"portNumber":["3080"],"localPortNumber":["3080"]}'
```

**Terminal 1: open the API tunnel** (the server must be running: section 3 if not). Leave it open.

```bash
aws ssm start-session --target i-09dcdf81daba8fa24 \
  --document-name AWS-StartPortForwardingSession \
  --parameters '{"portNumber":["8000"],"localPortNumber":["8080"]}'
```

**Last verified on AWS (2026-12-09):** everything in this section: login, JWT authorization in Swagger UI,
authenticated GET requests, and (version `67fe8d0`) both synthetic manuals uploaded → `ready` with 12 + 6
chunks and real embeddings, the search below answering `('OM-D', '3.2.a', 1, 1)` first, DLQ 0.

**In a browser (Swagger UI):** open `http://localhost:8080/docs`. Run `POST /auth/login` with *Try it out*, copy
`access_token` from the answer, click *Authorize* and paste it (the token only, without `Bearer`). Every request
from the page then carries the token until you reload it.

**Terminal 2: login, import, ingestion.** `localhost:8080` is now the server's API.

```bash
API=http://localhost:8080
curl -sS $API/health                                  # same answer as the public URL

# Log in: the password is typed hidden and is not kept in shell history
read -s "PW?Reviewer password: "; echo               # zsh; in bash: read -s -p "..." PW
TOKEN=$(curl -sS -X POST $API/auth/login -H 'Content-Type: application/json' \
  -d "{\"username\":\"reviewer\",\"password\":\"$PW\"}" | python3 -c 'import sys,json; print(json.load(sys.stdin)["access_token"])')
unset PW
AUTH="Authorization: Bearer $TOKEN"

# Synthetic test files: a requirement (ref prefixed TEST- so it can never clash with the real library)
# and the two synthetic manuals (real DOCX files with Word numbering; invented text)
printf 'ref,topic,text\nTEST-1,Test,Synthetic requirement for the deploy check.\n' > /tmp/aeroproof-test.csv
uv run --project ai-worker python evals/synthetic_manuals.py /tmp/aeroproof-synthetic

curl -sS -H "$AUTH" -F file=@/tmp/aeroproof-test.csv $API/requirements/import            # created / skipped
curl -sS -H "$AUTH" -F file=@/tmp/aeroproof-synthetic/synthetic-om-a.docx -F doc_type=OM-A $API/documents   # 202
curl -sS -H "$AUTH" -F file=@/tmp/aeroproof-synthetic/synthetic-om-d.docx -F doc_type=OM-D $API/documents   # 202
curl -sS -H "$AUTH" $API/documents                                                        # a few seconds later: both ready
```

- **Good:** import answers `{"total":1,"created":1,...}` (`skipped` on later runs); each upload answers 202
  with `"status":"queued"`; the document list then shows both `ready`.
- **Then:** 2b shows the worker log (`job received ... ingest_document`, `downloaded bytes=...`,
  `blocks=26 chunks=12` for OM-A, `blocks=14 chunks=6` for OM-D), and the DLQ check in 2a is 0.
- **Stuck in `queued`:** the worker is not consuming (2b). **`failed`:** its `error_code` says where
  (`api_error` with `embeddings_unavailable` in the worker log: OpenAI refused the embedding call, e.g. no credits or a wrong key; §4).
- The same files again → 409: the synthetic manuals are uploaded once per database. Test data is removed with
  the production reset (§8).

**Search on AWS.** `/internal/*` takes the service token, which never leaves the server: run the search inside
the worker container, which has it. The output holds only manuals, paths and ranks (no secret):

```bash
# The command goes in a JSON file: its quotes would not survive the shell otherwise
cat > /tmp/aeroproof-search.json <<'EOF'
{"commands": ["cd /opt/aeroproof && docker compose exec -T ai-worker python -c \"import os, httpx2; r = httpx2.post('http://compliance-api:8000/internal/search', headers={'Authorization': 'Bearer ' + os.environ['SERVICE_TOKEN']}, json={'query': 'NVG training', 'top_k': 3}, timeout=30); print([(x['doc_type'], x['section_path'], x['vector_rank'], x['text_rank']) for x in r.json()['results']])\""]}
EOF
CMD_ID=$(aws ssm send-command --instance-ids i-09dcdf81daba8fa24 --document-name AWS-RunShellScript \
  --parameters file:///tmp/aeroproof-search.json --query Command.CommandId --output text)
aws ssm wait command-executed --command-id "$CMD_ID" --instance-id i-09dcdf81daba8fa24
aws ssm get-command-invocation --command-id "$CMD_ID" --instance-id i-09dcdf81daba8fa24 \
  --query StandardOutputContent --output text
```

- **Good:** `[('OM-D', '3.2.a', 1, 1), ...]`: the NVG training item of OM-D first, found by both rankings.

**Assessment on AWS (M5, last verified 2026-12-11, version `310d121`).** Until M7 there is no endpoint that
shows findings, so the check ran in one SSM command inside the compliance-api container:
1. A reviewer token, made there with the API's own `create_access_token` and never printed.
2. `POST /requirements/import` of one synthetic requirement (`TEST-M5-1`).
3. `POST /runs` for it.
4. The finding and its evidence read from the database.

Result: run 1 `covered`, 2/2 quotes verified, 0 dropped, Langfuse trace in session `run-1` (from before
environments; new AWS runs are `production-run-<id>`, environment `production`) with one
`ChatAnthropic` generation per model call; DLQ 0. Every assessment spends Anthropic tokens (about $0.09 for
this one) and runs against every `ready` document: check first that only synthetic manuals are `ready`.

Close the tunnel with Ctrl-C in terminal 1.

---

## 8. Failure path and production reset (M9)

**Forced failure → retries → DLQ → alarm** (last verified 2026-12-11, version `e7ca7f6`). Send a ping job that always
fails (it only exercises the queue and the worker; nothing in the database):

```bash
QUEUE_URL=$(aws sqs get-queue-url --queue-name aeroproof-jobs --query QueueUrl --output text)
aws sqs send-message --queue-url "$QUEUE_URL" \
  --message-body '{"job_type":"ping","job_id":"forced-failure-1","payload":{"fail":true}}'
```

- **Expected (seen):** the worker log (§2b) shows `receive_count=1`, `2` after 30 s and `3` after another 60 s
  (`last_attempt=True`); SQS then moves the message to the DLQ (2a: 1); `aeroproof-dlq-not-empty` goes `ALARM`
  about 2 minutes later (state only, no notification).
- **Afterwards:** delete only that message from the DLQ (receive it, check its `job_id`, `delete-message` with its
  receipt handle); the alarm returns to `OK` within about 4 minutes.
- Run items and documents follow the same path, and their last attempt also marks them `failed` (retry from the
  UI); covered by the API and worker tests and checked locally in M8, not forced on AWS.

**Production reset before the real manuals** (owner decision 2026-12-11; done once, see the plan's M9 status).
Removes every requirement, manual, chunk, run, finding, evidence and review row and the uploaded files; keeps the
schema and `alembic_version`. Before it, check and record:

1. Every row and S3 object is test data: list documents (title, `s3_key`), requirement ref prefixes and runs; the
   bucket holds exactly the documents' keys. For the synthetic manuals the `word/document.xml` SHA-256 of each S3
   object equals that of the file regenerated by `evals/synthetic_manuals.py` / `evals/m4_manuals.py`.
2. Both queues 0 (visible, in flight, delayed).
3. A backup: a manual RDS snapshot (`aeroproof-db-pre-<reason>`), status `available`, besides the 1-day
   automated backup.

Then, in one SSM command inside compliance-api (one transaction; aborts unless the tables are exactly these
eight plus `alembic_version`; no `CASCADE`, so anything else referencing them stops it):
`TRUNCATE requirements, documents, chunks, runs, run_items, findings, evidence, review_events RESTART IDENTITY`,
and delete the listed S3 keys (`aws s3api delete-objects`). Check: every table 0, `alembic_version` unchanged,
bucket empty, `/health` ok, the smoke tests (§3) pass. **Undo:** restore the snapshot to a new instance
(`aws rds restore-db-instance-from-db-snapshot`) and point `DATABASE_URL` at it; the S3 files can be uploaded
again from the generators.

