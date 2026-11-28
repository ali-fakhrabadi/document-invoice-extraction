#!/bin/sh
# Record the walkthrough scenes from the running stack (real model, real documents).
# Output: e2e/out/demo/*.webm, joined into the MP4 as described in
# docs/demo/video-recording-notes.md. Needs a stack that has processed the test split.
#
#   DEMO_BASE_URL=http://127.0.0.1:8080 scripts/record-demo.sh
set -eu
cd "$(dirname "$0")/.."
mkdir -p e2e/out/demo
docker run --rm --network host -u "$(id -u)" -e HOME=/tmp -e PYTHONDONTWRITEBYTECODE=1 \
    -e DEMO_BASE_URL="${DEMO_BASE_URL:-http://127.0.0.1:${WEB_PORT:-8080}}" \
    -e DEMO_PASSWORD_FILE=/repo/secrets/demo_password -e DEMO_DATASET=/repo/evals/dataset \
    -e DEMO_OUT=/out/demo \
    -v "$PWD:/repo:ro" -v "$PWD/e2e/out:/out" -w /repo invoice-extraction-evals:local \
    python e2e/record_demo.py </dev/null
