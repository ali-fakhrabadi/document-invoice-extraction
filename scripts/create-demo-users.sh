#!/bin/sh
# Create the demo accounts (admin, reviewer, viewer) with the password in secrets/demo_password.
# The password goes to the CLI through the environment, never argv.
set -eu
cd "$(dirname "$0")/.."
EXTRACT_CLI_PASSWORD="$(cat secrets/demo_password)"
export EXTRACT_CLI_PASSWORD
for spec in "admin@ledgerline.example:admin:Ada Admin" \
            "rita.reviewer@ledgerline.example:reviewer:Rita Reviewer" \
            "victor.viewer@ledgerline.example:viewer:Victor Viewer"; do
    email=${spec%%:*}
    rest=${spec#*:}
    role=${rest%%:*}
    name=${rest#*:}
    docker compose exec -T -e EXTRACT_CLI_PASSWORD api \
        python -m app.cli create-user --email "$email" --role "$role" --full-name "$name" </dev/null \
        || echo "($email already exists?)"
done
