#!/bin/sh
# k6 load test (loadtest/api.js) against a throwaway stack in fixture mode: own Compose project,
# volumes and port (127.0.0.1:8093 by default), removed afterwards. The k6 summary goes to
# evals/out/loadtest-summary.json.
#
#   scripts/loadtest.sh                  # 20 browsing reviewers + 45 uploads/minute for 3 minutes
#   VUS=40 DURATION=5m scripts/loadtest.sh
#   API_CPUS=2 scripts/loadtest.sh       # the API container with two CPUs instead of one
set -eu
cd "$(dirname "$0")/.."
export COMPOSE_PROJECT_NAME="${LOADTEST_PROJECT:-invoice-extraction-load}"
export EXTRACT_LLM_PROVIDER=fixture WEB_BIND=127.0.0.1 WEB_PORT="${LOADTEST_PORT:-8093}"
K6_IMAGE="${K6_IMAGE:-grafana/k6:2.3.0}"
cleanup() { docker compose down -v --remove-orphans </dev/null >/dev/null 2>&1 || true; }
trap cleanup EXIT
docker compose up -d --wait </dev/null
scripts/create-demo-users.sh >/dev/null
scripts/seed-demo-erp.sh >/dev/null
mkdir -p evals/out
docker run --rm --network host -u "$(id -u)" -v "$PWD:/repo:ro" -v "$PWD/evals/out:/out" -w /repo \
    -e BASE_URL="http://127.0.0.1:$WEB_PORT" -e PASSWORD_FILE=/repo/secrets/demo_password \
    -e VUS="${VUS:-20}" -e DURATION="${DURATION:-3m}" \
    "$K6_IMAGE" run --quiet --summary-export "/out/${LOADTEST_SUMMARY:-loadtest-summary.json}" loadtest/api.js </dev/null \
    || status=$?
# The summary includes setup()'s return value: drop the access token before the file is kept.
sed -i 's/"token": "[^"]*"/"token": "<redacted>"/' "evals/out/${LOADTEST_SUMMARY:-loadtest-summary.json}"
exit "${status:-0}"
