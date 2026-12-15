#!/usr/bin/env bash
set -euo pipefail

# Idempotent PostgreSQL role & extension bootstrap for ClientVault.
# Executed by the official postgres entrypoint ONLY on fresh cluster initialization.
# Never weakens FORCE ROW LEVEL SECURITY or grants BYPASSRLS to application roles.

: "${POSTGRES_USER:?POSTGRES_USER must be set}"
: "${POSTGRES_DB:?POSTGRES_DB must be set}"
: "${POSTGRES_MIGRATOR_USER:=clientvault_migrator}"
: "${POSTGRES_MIGRATOR_PASSWORD:?POSTGRES_MIGRATOR_PASSWORD must be set}"
: "${CLIENTVAULT_APP_DB_USER:=clientvault_app}"
: "${CLIENTVAULT_APP_DB_PASSWORD:?CLIENTVAULT_APP_DB_PASSWORD must be set}"

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "postgres" \
  -v migrator_user="$POSTGRES_MIGRATOR_USER" \
  -v migrator_pw="$POSTGRES_MIGRATOR_PASSWORD" \
  -v app_user="$CLIENTVAULT_APP_DB_USER" \
  -v app_pw="$CLIENTVAULT_APP_DB_PASSWORD" \
  -v target_db="$POSTGRES_DB" <<'EOSQL'
SELECT format('CREATE ROLE %I LOGIN PASSWORD %L NOSUPERUSER NOCREATEDB NOCREATEROLE', :'migrator_user', :'migrator_pw')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'migrator_user')
\gexec

SELECT format('CREATE ROLE %I LOGIN PASSWORD %L NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS', :'app_user', :'app_pw')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'app_user')
\gexec

SELECT format('CREATE DATABASE %I OWNER %I', :'target_db', :'migrator_user')
WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = :'target_db')
\gexec

SELECT format('ALTER DATABASE %I OWNER TO %I', :'target_db', :'migrator_user')
\gexec
EOSQL

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
  -v migrator_user="$POSTGRES_MIGRATOR_USER" <<'EOSQL'
CREATE EXTENSION IF NOT EXISTS pgcrypto;
SELECT format('ALTER SCHEMA public OWNER TO %I', :'migrator_user')
\gexec
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
EOSQL
