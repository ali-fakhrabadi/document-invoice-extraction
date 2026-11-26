#!/usr/bin/env bash
# Runs once, when the PostgreSQL data volume is first initialised.
#
# Least-privilege roles on top of the bootstrap superuser:
#   extraction_owner  owns the "extraction" database and schema; runs migrations (DDL)
#   extraction_app    API and worker; reads and writes data, cannot change the schema
#
# Passwords come from mounted secret files and reach psql through its environment
# (\getenv), never through a command line where `ps` could show them.
set -euo pipefail

read_secret() {
    local file="/run/secrets/$1"
    if [[ ! -s "$file" ]]; then
        echo "missing or empty secret: $file" >&2
        exit 1
    fi
    cat "$file"
}

export EXTRACTION_OWNER_PASSWORD="$(read_secret db_owner_password)"
export EXTRACTION_APP_PASSWORD="$(read_secret db_app_password)"

psql --no-psqlrc -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<'SQL'
\getenv owner_password EXTRACTION_OWNER_PASSWORD
\getenv app_password EXTRACTION_APP_PASSWORD
\getenv db POSTGRES_DB

CREATE ROLE extraction_owner WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD :'owner_password';
CREATE ROLE extraction_app WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD :'app_password';

ALTER DATABASE :"db" OWNER TO extraction_owner;
REVOKE ALL ON DATABASE :"db" FROM PUBLIC;
GRANT CONNECT, TEMPORARY ON DATABASE :"db" TO extraction_app;

\connect :"db"
ALTER SCHEMA public OWNER TO extraction_owner;
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO extraction_app;
-- Tables and sequences the owner creates later (migrations) are usable by the app role.
ALTER DEFAULT PRIVILEGES FOR ROLE extraction_owner IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO extraction_app;
ALTER DEFAULT PRIVILEGES FOR ROLE extraction_owner IN SCHEMA public
    GRANT USAGE, SELECT ON SEQUENCES TO extraction_app;

-- Throwaway database for the integration tests, owned by the schema owner.
CREATE DATABASE extraction_test OWNER extraction_owner;
REVOKE ALL ON DATABASE extraction_test FROM PUBLIC;
GRANT CONNECT, TEMPORARY ON DATABASE extraction_test TO extraction_app;
\connect extraction_test
ALTER SCHEMA public OWNER TO extraction_owner;
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO extraction_app;
ALTER DEFAULT PRIVILEGES FOR ROLE extraction_owner IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO extraction_app;
ALTER DEFAULT PRIVILEGES FOR ROLE extraction_owner IN SCHEMA public
    GRANT USAGE, SELECT ON SEQUENCES TO extraction_app;
SQL
