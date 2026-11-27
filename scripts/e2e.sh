#!/bin/sh
# Browser end-to-end tests (e2e/) against a throwaway stack in fixture mode: its own Compose
# project, volumes and port (127.0.0.1:8092 by default), removed afterwards. Needs the images
# (docker compose build) and the evals image, which has Chromium for Playwright:
#
#   docker build -t invoice-extraction-evals:local evals
#   scripts/e2e.sh
#
# E2E_KEEP=1 leaves the stack running for a look in a browser.
set -eu
cd "$(dirname "$0")/.."
export COMPOSE_PROJECT_NAME="${E2E_PROJECT:-invoice-extraction-e2e}"
export EXTRACT_LLM_PROVIDER=fixture WEB_BIND=127.0.0.1 WEB_PORT="${E2E_PORT:-8092}"
cleanup() {
    if [ "${E2E_KEEP:-0}" != 1 ]; then
        docker compose down -v --remove-orphans </dev/null >/dev/null 2>&1 || true
    fi
}
trap cleanup EXIT
docker compose up -d --wait </dev/null
scripts/create-demo-users.sh >/dev/null
scripts/seed-demo-erp.sh >/dev/null
status=0
docker run --rm --network host -u "$(id -u)" -e HOME=/tmp \
    -e E2E_BASE_URL="http://127.0.0.1:$WEB_PORT" -e E2E_PASSWORD_FILE=secrets/demo_password \
    -v "$PWD:/repo:ro" -w /repo invoice-extraction-evals:local \
    python -m pytest -q -p no:cacheprovider e2e "$@" </dev/null || status=$?
if [ "$status" != 0 ]; then
    docker compose logs --tail 80 api worker </dev/null || true
fi
exit "$status"
