#!/usr/bin/env bash
# Smoke test for the single-host install: bring the stack up with the evaluation profile, check /readyz through the
# API and through the frontend proxy, then tear everything down (including volumes).
# Needs the four images to exist locally (scripts/build_images.sh). Throwaway credentials are generated per run.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
PROJECT="dpe-smoke-$$"
API_PORT="${SMOKE_API_PORT:-18000}"
WEB_PORT="${SMOKE_FRONTEND_PORT:-18080}"
ENV_FILE="$(mktemp)"
PASSWORD="$(openssl rand -hex 16)"

cat > "$ENV_FILE" <<EOF
DPE_IMAGE_TAG=$(tr -d '[:space:]' < "$ROOT/VERSION")
DPE_PULL_POLICY=never
POSTGRES_PASSWORD=$PASSWORD
DPE_DATABASE_URL=postgresql://dpe:$PASSWORD@postgres:5432/dpe
DPE_API_PORT=$API_PORT
DPE_FRONTEND_PORT=$WEB_PORT
DPE_FRONTEND_BIND=127.0.0.1
EOF

compose() { docker compose -p "$PROJECT" --env-file "$ENV_FILE" -f "$HERE/docker-compose.yml" --profile evaluation "$@"; }
cleanup() {
  status=$?
  if [ $status -ne 0 ]; then compose ps -a || true; compose logs --no-color --tail 60 || true; fi
  compose down -v --remove-orphans >/dev/null 2>&1 || true
  rm -f "$ENV_FILE"
  exit $status
}
trap cleanup EXIT

compose up -d --wait --wait-timeout 180

check() {
  local url="$1" i
  for i in $(seq 1 30); do
    if curl -fsS "$url" -o /tmp/dpe-smoke-body; then echo "OK $url: $(cat /tmp/dpe-smoke-body)"; return 0; fi
    sleep 2
  done
  echo "FAILED $url" >&2
  return 1
}
check "http://127.0.0.1:$API_PORT/healthz"
check "http://127.0.0.1:$API_PORT/readyz"
check "http://127.0.0.1:$WEB_PORT/nginx-health"
check "http://127.0.0.1:$WEB_PORT/api/readyz"
echo "compose smoke test passed"
