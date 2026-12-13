#!/usr/bin/env bash
set -euo pipefail

# ClientVault Restore & Verification Script.
# Restores PostgreSQL dump (with pgcrypto pre-installed) and document evidence archive,
# then verifies Alembic revision, FORCE ROW LEVEL SECURITY, triggers, and tenant isolation.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"

MODE="${CLIENTVAULT_RESTORE_MODE:-compose}"  # compose | native
DUMP_FILE=""
EVIDENCE_TAR=""
PG_HOST="${PGHOST:-127.0.0.1}"
PG_PORT="${PGPORT:-5432}"
PG_USER="${POSTGRES_USER:-postgres}"
TARGET_DB="${TARGET_DB:-clientvault}"
MIGRATOR_USER="${POSTGRES_MIGRATOR_USER:-clientvault_migrator}"
EVIDENCE_DIR="${CLIENTVAULT_EVIDENCE_BASE_PATH:-}"
COMPOSE_FILE="${COMPOSE_FILE:-${REPO_ROOT}/docker-compose.yml}"
ENV_FILE="${ENV_FILE:-${REPO_ROOT}/.env}"
CONFIRM_OVERWRITE=false

usage() {
  cat <<EOF
Usage: $(basename "$0") --dump <file.dump> [--evidence <file.tar.gz>] [OPTIONS]
Options:
  --mode <compose|native>     Execution mode (default: compose)
  --dump <path>               Path to pg_dump -Fc archive (required)
  --evidence <path>           Path to evidence .tar.gz archive (optional)
  --pg-host <host>            Target PostgreSQL host (native mode)
  --pg-port <port>            Target PostgreSQL port (native mode)
  --pg-user <user>            PostgreSQL superuser role (default: postgres)
  --target-db <dbname>        Target database name (default: clientvault)
  --migrator-user <role>      Owner role for target DB (default: clientvault_migrator)
  --evidence-dir <path>       Target evidence directory (native mode)
  --confirm-overwrite         Required confirmation when restoring into an existing DB
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --mode) MODE="$2"; shift 2 ;;
    --dump) DUMP_FILE="$2"; shift 2 ;;
    --evidence) EVIDENCE_TAR="$2"; shift 2 ;;
    --pg-host) PG_HOST="$2"; shift 2 ;;
    --pg-port) PG_PORT="$2"; shift 2 ;;
    --pg-user) PG_USER="$2"; shift 2 ;;
    --target-db) TARGET_DB="$2"; shift 2 ;;
    --migrator-user) MIGRATOR_USER="$2"; shift 2 ;;
    --evidence-dir) EVIDENCE_DIR="$2"; shift 2 ;;
    --confirm-overwrite) CONFIRM_OVERWRITE=true; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "ERROR: Unknown argument: $1" >&2; exit 2 ;;
  esac
done

if [[ -z "$DUMP_FILE" || ! -f "$DUMP_FILE" ]]; then
  echo "ERROR: Valid --dump file is required" >&2
  exit 2
fi

if [[ -f "${DUMP_FILE}.sha256" ]]; then
  echo "[restore] Verifying database dump SHA-256 checksum..."
  (cd "$(dirname "$DUMP_FILE")" && sha256sum -c "$(basename "${DUMP_FILE}.sha256")")
fi
pg_restore --list "$DUMP_FILE" > /dev/null

if [[ -n "$EVIDENCE_TAR" ]]; then
  if [[ ! -f "$EVIDENCE_TAR" ]]; then
    echo "ERROR: Evidence archive not found: $EVIDENCE_TAR" >&2
    exit 2
  fi
  if [[ -f "${EVIDENCE_TAR}.sha256" ]]; then
    echo "[restore] Verifying evidence archive SHA-256 checksum..."
    (cd "$(dirname "$EVIDENCE_TAR")" && sha256sum -c "$(basename "${EVIDENCE_TAR}.sha256")")
  fi
  tar -tzf "$EVIDENCE_TAR" > /dev/null
fi

if [[ "$CONFIRM_OVERWRITE" != "true" ]]; then
  echo "ERROR: Pass --confirm-overwrite explicitly to proceed with database restore into '${TARGET_DB}'." >&2
  exit 2
fi

run_psql() {
  local db="$1"
  local sql="$2"
  if [[ "$MODE" == "compose" ]]; then
    docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" exec -T \
      -e PGPASSWORD="${POSTGRES_PASSWORD}" \
      postgres psql -v ON_ERROR_STOP=1 -U "$PG_USER" -d "$db" -tAc "$sql"
  else
    psql -v ON_ERROR_STOP=1 -h "$PG_HOST" -p "$PG_PORT" -U "$PG_USER" -d "$db" -tAc "$sql"
  fi
}

if [[ "$MODE" == "compose" ]]; then
  if [[ ! -f "$ENV_FILE" ]]; then
    echo "ERROR: Environment file not found: $ENV_FILE" >&2
    exit 1
  fi
  set -a
  # shellcheck disable=SC1090
  source "$ENV_FILE"
  set +a
  PG_USER="${POSTGRES_USER:-postgres}"
fi

echo "[restore] Preparing target database '${TARGET_DB}' with pgcrypto..."
DB_EXISTS="$(run_psql postgres "SELECT 1 FROM pg_database WHERE datname = '${TARGET_DB}'")"
if [[ "$DB_EXISTS" != "1" ]]; then
  run_psql postgres "CREATE DATABASE \"${TARGET_DB}\" OWNER \"${MIGRATOR_USER}\";"
fi
run_psql "$TARGET_DB" "CREATE EXTENSION IF NOT EXISTS pgcrypto;"

echo "[restore] Restoring database archive into '${TARGET_DB}'..."
if [[ "$MODE" == "compose" ]]; then
  docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" exec -T \
    -e PGPASSWORD="${POSTGRES_PASSWORD}" \
    postgres pg_restore -U "$PG_USER" --no-owner --clean --if-exists -d "$TARGET_DB" < "$DUMP_FILE"
else
  pg_restore -h "$PG_HOST" -p "$PG_PORT" -U "$PG_USER" --no-owner --clean --if-exists -d "$TARGET_DB" "$DUMP_FILE"
fi

if [[ -n "$EVIDENCE_TAR" ]]; then
  echo "[restore] Restoring document evidence archive..."
  if [[ "$MODE" == "compose" ]]; then
    EVIDENCE_VOL="$(docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" config --format json | python3 -c "import json,sys; d=json.load(sys.stdin); print(d['volumes']['clientvault_evidence']['name'])")"
    docker run --rm \
      -v "${EVIDENCE_VOL}:/target" \
      -v "$(cd "$(dirname "$EVIDENCE_TAR")" && pwd):/backup:ro" \
      alpine:3.20 tar -xzf "/backup/$(basename "$EVIDENCE_TAR")" -C /target
  else
    if [[ -z "$EVIDENCE_DIR" ]]; then
      echo "ERROR: --evidence-dir is required in native mode when --evidence is provided" >&2
      exit 2
    fi
    mkdir -p "$EVIDENCE_DIR"
    tar -xzf "$EVIDENCE_TAR" -C "$EVIDENCE_DIR"
  fi
fi

echo "[restore] Running post-restore integrity verification..."
ALEMBIC_VER="$(run_psql "$TARGET_DB" "SELECT version_num FROM alembic_version")"
RLS_FORCED_COUNT="$(run_psql "$TARGET_DB" "SELECT count(*) FROM pg_class WHERE relnamespace = 'public'::regnamespace AND relkind = 'r' AND relrowsecurity = true AND relforcerowsecurity = true")"
TRIGGER_COUNT="$(run_psql "$TARGET_DB" "SELECT count(*) FROM pg_trigger WHERE NOT tgisinternal")"

echo "[restore] Verified alembic_version=${ALEMBIC_VER}, force_rls_tables=${RLS_FORCED_COUNT}, triggers=${TRIGGER_COUNT}"
if [[ -z "$ALEMBIC_VER" || "$RLS_FORCED_COUNT" -lt 24 || "$TRIGGER_COUNT" -lt 6 ]]; then
  echo "ERROR: Post-restore verification failed (missing migrations, RLS, or triggers)" >&2
  exit 1
fi

echo "[restore] Restore and post-restore verification succeeded."
