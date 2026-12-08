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
| Public URL | `http://13.53.103.7` (Elastic IP; plain HTTP for now) |
| EC2 instance | `i-09dcdf81daba8fa24` (`aeroproof-app`) |
| Database | RDS `aeroproof-db` |
| Queues | `aeroproof-jobs`, dead-letter queue `aeroproof-jobs-dlq` |

---

## 1. Quick health check (1 minute)

**1a. Does the app answer?** No AWS login needed.

```bash
curl -i --max-time 5 http://13.53.103.7/health   # ask the API for its health; give up after 5 s
```

- **Good:** `{"status":"ok","service":"compliance-api","version":"<commit sha>","db":"ok"}`. The API runs, and it
  reached the database.
- **Times out:** the instance is almost certainly stopped (see section 4). Go to section 3.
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

CD starts the server if it is stopped, waits for SSM, deploys `main`, sends a test job through the queue, and
checks the public `/health`. It takes about 1 minute. Green means the deployment and its automated smoke checks passed.

---

## 4. Known problems

| What you see | Why | What to do |
|---|---|---|
| `curl` times out; EC2 `stopped` | The course budget keeper stops servers at **01:00, 08:00 and 16:00** (Israel time) | Section 3 |
| `503 db_unavailable` | Database not `available` | 2a. If RDS is `stopped`: `aws rds start-db-instance --db-instance-identifier aeroproof-db` (takes several minutes), then 1a |
| Old `version` in 1a | The last CD run failed or never ran | 1c, read the failed step, fix, redeploy |
| DLQ above 0 | A job failed 3 times | 2b to read the error. Look at the message before deleting it |
| SSM `None` right after a start | The agent needs about a minute to connect | Wait, then repeat 2a |

The budget keeper also **terminates** a server that has been stopped for 15 days. Any deploy starts it, so this
matters only if nothing deploys for two weeks.

---

## 5. Before a demo

1. **The day before:** 1b and 1c pass. `main` holds the version you want to show.
2. **About 30 minutes before**, after the budget keeper's last stop (demo at 17:00 → after 16:00): run section 3
   and wait for green.
3. Run 1a (right SHA) and the DLQ check in 2a (0).
4. Plain HTTP: no real manuals on the deployed system until HTTPS is in place (`docs/decisions.md`, Open).

From M9 on, a scripted demo smoke test replaces step 2.

---

## 6. Local stack (no AWS)

```bash
# Build both images and start everything: Postgres + pgvector, fake AWS (moto), the API and the worker
docker compose -f docker-compose.yml -f docker-compose.local.yml up --build

# In a second terminal:
curl -sS localhost:8000/health   # API
curl -sS localhost:8001/health   # worker

# Stop everything. The local database is kept; adding -v would delete it too
docker compose -f docker-compose.yml -f docker-compose.local.yml down
```

Tests, the same as CI runs them. Run each line from the repo root. use (command) for a subshell:

```bash
(cd compliance-api && uv run pytest)   # API tests
(cd ai-worker && uv run pytest)        # worker tests
```
