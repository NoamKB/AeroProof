#!/bin/bash
# Deploy one commit on the AeroProof app host. Run by CD through SSM Run Command, as root:
#   deploy.sh <git-sha> <smoke-job-id>
# Exits non-zero on any failure, so the CD job fails.
#
# No "set -x" and no secret is ever printed: SSM keeps this output, and in the shared account
# other administrators can read it.
set -euo pipefail

SHA="$1"
SMOKE_JOB_ID="$2"

REGION=eu-north-1
REPO=NoamKB/AeroProof
APP_DIR=/opt/aeroproof
PARAMETER=/aeroproof/prod/env
HEALTH_TIMEOUT_SECONDS=90
SMOKE_TIMEOUT_SECONDS=60
LOCK_WAIT_SECONDS=300

log() { echo "[deploy] $*"; }

# Also run the SSM-tunnel frontend (docker-compose.yml, profile "aws"), for every compose command
export COMPOSE_PROFILES=aws

# Read one KEY=value from .env without sourcing it (sourcing would execute its content)
env_value() { sed -n "s/^$1=//p" "$APP_DIR/.env"; }

# Wait until a /health URL answers with this commit's version. An optional third argument is a
# request header (the public frontend needs CloudFront's origin header).
# A deadline on bash's SECONDS counter, so the time spent in curl counts too.
wait_for_version() {
  local name="$1" url="$2" header="${3:-x-none: 1}" body=""
  local deadline=$((SECONDS + HEALTH_TIMEOUT_SECONDS))
  while ((SECONDS < deadline)); do
    body=$(curl -fsS --max-time 2 -H "$header" "$url" 2>/dev/null || true)
    if [[ "$body" == *"\"version\":\"$SHA\""* ]]; then
      log "$name healthy: $body"
      return 0
    fi
    sleep 1
  done
  log "$name not healthy with version $SHA after ${HEALTH_TIMEOUT_SECONDS}s; last answer: ${body:-none}"
  return 1
}

# On failure: show container state and recent logs (the apps never log secrets)
on_error() {
  log "FAILED; container state and recent logs:"
  docker compose ps || true
  docker compose logs --tail 40 || true
}

ACCOUNT_ID=$(aws sts get-caller-identity --query Account --output text)
REGISTRY="${ACCOUNT_ID}.dkr.ecr.${REGION}.amazonaws.com"

# One deploy at a time on this host, even if a cancelled workflow left its SSM command running.
# The lock is released when this script exits, however it exits.
exec 9> /run/aeroproof-deploy.lock
flock -w "$LOCK_WAIT_SECONDS" 9 || { log "another deploy still running after ${LOCK_WAIT_SECONDS}s"; exit 1; }

mkdir -p "$APP_DIR"
cd "$APP_DIR"
trap on_error ERR

log "commit $SHA"

# 1. The compose file of exactly this commit (public repository)
curl -fsSL "https://raw.githubusercontent.com/${REPO}/${SHA}/docker-compose.yml" -o docker-compose.yml.new
mv docker-compose.yml.new docker-compose.yml

# 2. .env from Parameter Store, readable by root only, plus the images to run.
#    Written to a temporary file first, so a failed read never leaves a half-written .env.
umask 077
aws ssm get-parameter --region "$REGION" --name "$PARAMETER" --with-decryption \
  --query Parameter.Value --output text > .env.new
# IMAGE_REGISTRY is everything before "/<service>" in docker-compose.yml: the registry plus the
# "aeroproof" namespace of the ECR repositories (aeroproof/compliance-api, aeroproof/ai-worker,
# aeroproof/frontend).
# LANGFUSE_TRACING_ENVIRONMENT: this host's traces are "production" in Langfuse (decisions A23)
# COOKIE_SECURE: browsers reach the public frontend over HTTPS only (CloudFront, decisions R23)
{
  echo "IMAGE_REGISTRY=${REGISTRY}/aeroproof"
  echo "IMAGE_TAG=${SHA}"
  echo "LANGFUSE_TRACING_ENVIRONMENT=production"
  echo "COOKIE_SECURE=true"
} >> .env.new
# Without the origin secret the public frontend would answer anyone: refuse to deploy
grep -q '^ORIGIN_VERIFY_SECRET=.\+' .env.new || { log "ORIGIN_VERIFY_SECRET missing in $PARAMETER"; exit 1; }
mv .env.new .env
umask 022
log ".env written (keys: $(cut -d= -f1 .env | tr '\n' ' '))"

# 3. Pull the new images
aws ecr get-login-password --region "$REGION" \
  | docker login --username AWS --password-stdin "$REGISTRY" > /dev/null
docker compose pull --quiet

# 4. Database migrations, with the new API image, before the new containers start.
#    A one-off container (--rm, no published ports) next to the running old version. If a
#    migration fails, the deploy stops here and the old containers keep running. So a migration
#    must also work with the old code for those few seconds (add columns/tables; never rename or
#    drop in the same deploy).
log "migrating database"
docker compose run --rm --no-deps compliance-api alembic upgrade head

# 5. Start the new images
docker compose up -d --remove-orphans

# 6. The services run this commit (compliance-api's and ai-worker's ports are reachable from the
#    instance only). The frontend's /health forwards the API's: it proves port 80 serves the UI and
#    that the UI reaches the API. Without CloudFront's header the public frontend must refuse (403).
ORIGIN_HEADER="x-origin-verify: $(env_value ORIGIN_VERIFY_SECRET)"
wait_for_version compliance-api "http://127.0.0.1:8000/health"
wait_for_version ai-worker "http://127.0.0.1:8001/health"
wait_for_version frontend "http://127.0.0.1/health" "$ORIGIN_HEADER"
wait_for_version frontend-tunnel "http://127.0.0.1:3080/health"
code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 http://127.0.0.1/health)
[ "$code" = 403 ] || { log "frontend answered $code without the origin header (expected 403)"; false; }
log "frontend refuses requests without the origin header"

# 7. Smoke test: one ping job through the real queue (sent with the instance role)
aws sqs send-message --region "$REGION" --queue-url "$(env_value SQS_QUEUE_URL)" \
  --message-body "{\"job_type\":\"ping\",\"job_id\":\"${SMOKE_JOB_ID}\",\"payload\":{}}" \
  --query MessageId --output text > /dev/null
log "smoke job sent: job_id=${SMOKE_JOB_ID}"

# grep without -q: with pipefail, "grep -q" can end the pipe early and make it look failed
smoke_processed() {
  docker compose logs ai-worker 2>/dev/null \
    | grep "ping job processed job_id=${SMOKE_JOB_ID}$" > /dev/null
}
smoke_deadline=$((SECONDS + SMOKE_TIMEOUT_SECONDS))
while ((SECONDS < smoke_deadline)); do
  smoke_processed && break
  sleep 1
done
smoke_processed || { log "smoke job not processed within ${SMOKE_TIMEOUT_SECONDS}s"; false; }
log "smoke job processed"

# 7b. Signed-in reads through the UI's /api proxy (cookie → JWT → compliance-api → database).
#     A reviewer token is made inside compliance-api (it holds JWT_SECRET) and never printed.
TOKEN=$(docker compose exec -T compliance-api python -c \
  "from app.auth import create_access_token; from app.config import get_settings; print(create_access_token(get_settings().reviewer_username)[0])")
for path in documents requirements runs; do
  code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 -H "$ORIGIN_HEADER" \
    -b "aeroproof_token=$TOKEN" "http://127.0.0.1/api/$path")
  [ "$code" = 200 ] || { unset TOKEN; log "GET /api/$path signed in answered $code"; false; }
done
unset TOKEN
log "signed-in reads ok: documents, requirements, runs"

# 8. Free disk space: remove images no container uses (previous commits)
docker image prune -af > /dev/null

log "deployed $SHA"
