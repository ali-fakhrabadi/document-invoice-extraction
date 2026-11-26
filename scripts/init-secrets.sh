#!/bin/sh
# Generate local secrets once. Files are git-ignored and mounted as Docker secrets.
set -eu
cd "$(dirname "$0")/.."
mkdir -p secrets
# The directory is private to the owner; the files are world-readable so the non-root users in
# the containers can read their bind-mounted copies. Nobody else on the host can reach them
# through the 0700 directory.
chmod 700 secrets
umask 022
random() {
    # 48 random bytes, base64url without padding: safe in URLs, SQL and headers.
    openssl rand -base64 48 | tr '+/' '-_' | tr -d '=\n'
}
for name in postgres_superuser_password db_owner_password db_app_password jwt_secret \
    demo_password erp_token erp_admin_token webhook_secret; do
    if [ ! -s "secrets/$name" ]; then
        random > "secrets/$name"
        echo "created secrets/$name"
    fi
done
for name in openai_api_key anthropic_api_key; do
    if [ ! -e "secrets/$name" ]; then
        : > "secrets/$name"
        echo "created empty secrets/$name (only needed with that provider)"
    fi
done
chmod 644 secrets/*
