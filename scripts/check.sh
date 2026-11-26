#!/bin/sh
# Lint, type-check and test the backend in the devtools container against the stack's
# PostgreSQL (the extraction_test database):
#
#   scripts/check.sh              # everything
#   scripts/check.sh pytest -k queue
#
# Needs secrets (scripts/init-secrets.sh) and the postgres service (started if not running).
set -eu
cd "$(dirname "$0")/.."
export DEV_UID="${DEV_UID:-$(id -u)}"
docker compose up -d --wait postgres >/dev/null
run() { docker compose --profile dev run --rm -T devtools "$@"; }
if [ "$#" -gt 0 ]; then
    run "$@"
    exit
fi
run ruff check .
run ruff format --check .
run mypy app
run pytest -p no:cacheprovider --cov=app --cov-report=term --cov-fail-under=85
