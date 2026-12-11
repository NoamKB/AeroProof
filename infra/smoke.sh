#!/bin/bash
# Public smoke test of the deployed AeroProof, from outside AWS. Run by CD after every deploy, and by
# hand before a demo (runbook §5):
#   infra/smoke.sh <https app url> <git sha> [<origin url>]
# Checks only what a stranger can see: no sign-in, no secret. The signed-in path, the queue and the
# worker are checked on the server by infra/ec2/deploy.sh.
set -euo pipefail

APP_URL="${1%/}"
SHA="$2"
ORIGIN_URL="${3:-}"
FAILED=0

ok() { echo "ok    $*"; }
fail() { echo "FAIL  $*"; FAILED=1; }

# status <url> [curl options...]: the HTTP status code only (000 when nothing answers)
status() { local url="$1"; shift; curl -s -o /dev/null -w '%{http_code}' --max-time 10 "$@" "$url" || true; }

# 1. HTTPS serves this commit (retried: CloudFront may still reach the old containers for a moment)
body=""
for _ in $(seq 10); do
  body=$(curl -fsS --max-time 10 "$APP_URL/health" 2>/dev/null || true)
  [[ "$body" == *"\"version\":\"$SHA\""* ]] && break
  sleep 3
done
if [[ "$body" == *"\"version\":\"$SHA\""* && "$body" == *'"db":"ok"'* ]]; then
  ok "health over HTTPS: version $SHA, database ok"
else
  fail "health over HTTPS does not report $SHA with db ok; last answer: ${body:-none}"
fi

# 2. Plain HTTP is redirected to HTTPS
http_url="http://${APP_URL#https://}/login"
location=$(curl -s -o /dev/null -w '%{redirect_url}' --max-time 10 "$http_url" || true)
[[ "$location" == https://* ]] && ok "HTTP redirects to HTTPS" || fail "HTTP is not redirected to HTTPS (${location:-no redirect})"

# 3. The sign-in page loads, with HSTS
headers=$(curl -s -D - -o /dev/null --max-time 10 "$APP_URL/login" || true)
[[ "$headers" == "HTTP/"*" 200"* ]] && ok "sign-in page 200" || fail "sign-in page: $(head -1 <<<"$headers")"
grep -qi '^strict-transport-security:' <<<"$headers" && ok "HSTS header present" || fail "no HSTS header"

# 4. Without a session: pages go to sign-in, the API answers 401, and its answers are not cacheable
location=$(curl -s -o /dev/null -w '%{http_code} %header{location}' --max-time 10 "$APP_URL/runs" || true)
[[ "$location" == "307 /login" ]] && ok "page without session → /login" || fail "page without session: $location"
headers=$(curl -s -D - -o /dev/null --max-time 10 "$APP_URL/api/runs" || true)
[[ "$headers" == "HTTP/"*" 401"* ]] && ok "API without session 401" || fail "API without session: $(head -1 <<<"$headers")"
grep -qi '^cache-control: private, no-store' <<<"$headers" && ok "API answer is private, no-store" || fail "API answer is cacheable"

# 5. The worker's /internal/* API is never reachable through the proxy, also with dot segments
for path in "/api/internal/search" "/api/runs/%2e%2e/internal/search" "/api/runs/..%2finternal/search"; do
  code=$(status "$APP_URL$path" --path-as-is)
  [ "$code" = 404 ] && ok "$path → 404" || fail "$path → $code (expected 404)"
done

# 6. The server itself does not answer from the internet (only CloudFront may reach it)
if [ -n "$ORIGIN_URL" ]; then
  code=$(curl -s -o /dev/null -w '%{http_code}' --connect-timeout 5 --max-time 8 "$ORIGIN_URL/health" || true)
  [ "$code" = 000 ] && ok "origin $ORIGIN_URL not reachable directly" || fail "origin answered $code directly"
fi

[ "$FAILED" = 0 ] && echo "smoke test passed" || { echo "smoke test FAILED"; exit 1; }
