#!/usr/bin/env bash
# Smoke test for the bundled Elasticsearch and Kibana (profile bundled-elastic, PILOT ONLY). Starts only elastic-setup,
# elasticsearch, elastic-bootstrap and kibana, then checks over https with the generated CA: version 9.6.x, anonymous
# access refused (401), Kibana available, and the trial license started because DPE_ELASTIC_START_TRIAL=true is set.
# Needs Docker, vm.max_map_count >= 1048576 and about 4 GB of free memory. Pulls the pinned official images.
# Throwaway project and volumes; everything is removed on exit.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT="dpe-smoke-elastic-$$"
KIBANA_PORT="${SMOKE_KIBANA_PORT:-15601}"
ENV_FILE="$(mktemp)"
{
  echo "DPE_IMAGE_TAG=smoke"
  echo "DPE_DATABASE_URL=postgresql://dpe@localhost:5432/dpe"
  echo "DPE_ELASTIC_START_TRIAL=true"
  echo "DPE_KIBANA_PORT=$KIBANA_PORT"
  echo "DPE_KIBANA_BIND=127.0.0.1"
} > "$ENV_FILE"
compose() { docker compose -p "$PROJECT" --env-file "$ENV_FILE" -f "$HERE/docker-compose.yml" --profile bundled-elastic "$@"; }
cleanup() {
  status=$?
  if [ $status -ne 0 ]; then compose ps -a || true; compose logs --no-color --tail 80 || true; fi
  compose down -v --remove-orphans >/dev/null 2>&1 || true
  rm -f "$ENV_FILE"
  exit $status
}
trap cleanup EXIT
compose up -d --wait --wait-timeout 420 elastic-setup elasticsearch elastic-bootstrap kibana
compose logs --no-color elastic-bootstrap | grep -q "STARTING 30-DAY ELASTIC TRIAL LICENSE"
# Run the checks inside the containers (CA and passwords are there; nothing secret is printed).
es() { compose exec -T elasticsearch bash -c "$1"; }
code="$(es 'curl -s -o /dev/null -w "%{http_code}" --cacert config/certs/ca.crt https://localhost:9200/')"
[ "$code" = 401 ] || { echo "anonymous request returned $code, expected 401" >&2; exit 1; }
version="$(es 'curl -sf --cacert config/certs/ca.crt -u "elastic:$(cat /secrets/elastic-password)" https://localhost:9200/' | tr -d '\n ' | sed -nE 's/.*"number":"([^"]+)".*/\1/p')"
case "$version" in 9.6.*) echo "OK Elasticsearch $version over https, anonymous refused";; *) echo "unexpected version: $version" >&2; exit 1;; esac
license="$(es 'curl -sf --cacert config/certs/ca.crt -u "elastic:$(cat /secrets/elastic-password)" https://localhost:9200/_license' | tr -d '\n ')"
case "$license" in *'"type":"trial"'*) echo "OK license type trial";; *) echo "license is not trial" >&2; exit 1;; esac
kibana="$(compose exec -T kibana bash -c 'curl -sf --cacert /certs/ca.crt -u "kibana_system:$(cat /secrets/kibana-system-password)" https://localhost:5601/api/status' | tr -d '\n ')"
case "$kibana" in *'"level":"available"'*) echo "OK Kibana available";; *) echo "Kibana is not available" >&2; exit 1;; esac
echo "bundled elastic smoke test passed"
