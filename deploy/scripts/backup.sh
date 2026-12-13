#!/usr/bin/env bash
set -euo pipefail

# ClientVault Backup Script: PostgreSQL (pg_dump -Fc) + Document Evidence Archive + Integrity Verification.
# Never prints database passwords or encryption keys.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"

MODE="${CLIENTVAULT_BACKUP_MODE:-compose}"  # compose | native
BACKUP_ROOT="${CLIENTVAULT_BACKUP_DIR:-${REPO_ROOT}/storage/backups}"
RETENTION_DAYS="${BACKUP_RETENTION_DAYS:-30}"
PG_HOST="${PGHOST:-127.0.0.1}"
PG_PORT="${PGPORT:-5432}"
PG_USER="${POSTGRES_USER:-postgres}"
PG_DB="${POSTGRES_DB:-clientvault}"
EVIDENCE_DIR="${CLIENTVAULT_EVIDENCE_BASE_PATH:-${REPO_ROOT}/storage/evidence}"
COMPOSE_FILE="${COMPOSE_FILE:-${REPO_ROOT}/docker-compose.yml}"
ENV_FILE="${ENV_FILE:-${REPO_ROOT}/.env}"

usage() {
  cat <<EOF
Usage: $(basename "$0") [OPTIONS]
Options:
  --mode <compose|native>   Execution mode (default: compose)
  --backup-dir <path>       Backup output directory
  --retention-days <days>   Delete backups older than N days (default: 30; 0 disables pruning)
  --pg-host <host>          PostgreSQL host (native mode)
  --pg-port <port>          PostgreSQL port (native mode)
  --pg-user <user>          PostgreSQL BYPASSRLS/superuser role (default: postgres)
  --pg-db <dbname>          PostgreSQL database name (default: clientvault)
  --evidence-dir <path>     Evidence storage directory (native mode)
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --mode) MODE="$2"; shift 2 ;;
    --backup-dir) BACKUP_ROOT="$2"; shift 2 ;;
    --retention-days) RETENTION_DAYS="$2"; shift 2 ;;
    --pg-host) PG_HOST="$2"; shift 2 ;;
    --pg-port) PG_PORT="$2"; shift 2 ;;
    --pg-user) PG_USER="$2"; shift 2 ;;
    --pg-db) PG_DB="$2"; shift 2 ;;
    --evidence-dir) EVIDENCE_DIR="$2"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "ERROR: Unknown argument: $1" >&2; exit 2 ;;
  esac
done

umask 077
mkdir -p "${BACKUP_ROOT}"
chmod 0700 "${BACKUP_ROOT}"

STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
OUT_DIR="${BACKUP_ROOT}/${STAMP}"
mkdir -p "${OUT_DIR}"

DB_DUMP="${OUT_DIR}/clientvault_db_${STAMP}.dump"
EV_TAR="${OUT_DIR}/clientvault_evidence_${STAMP}.tar.gz"
MANIFEST="${OUT_DIR}/manifest_${STAMP}.json"

echo "[backup] Starting ClientVault backup (${STAMP}, mode=${MODE})"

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
  PG_DB="${POSTGRES_DB:-clientvault}"

  docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" exec -T \
    -e PGPASSWORD="${POSTGRES_PASSWORD}" \
    postgres pg_dump -U "$PG_USER" -Fc --no-owner "$PG_DB" > "$DB_DUMP"

  # Archive persistent evidence volume safely via a read-only mount
  EVIDENCE_VOL="$(docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" config --format json | python3 -c "import json,sys; d=json.load(sys.stdin); print(d['volumes']['clientvault_evidence']['name'])")"
  docker run --rm \
    -v "${EVIDENCE_VOL}:/source:ro" \
    -v "${OUT_DIR}:/backup" \
    alpine:3.20 tar -czf "/backup/$(basename "$EV_TAR")" -C /source .
elif [[ "$MODE" == "native" ]]; then
  pg_dump -h "$PG_HOST" -p "$PG_PORT" -U "$PG_USER" -Fc --no-owner -f "$DB_DUMP" "$PG_DB"
  mkdir -p "$EVIDENCE_DIR"
  tar -czf "$EV_TAR" -C "$EVIDENCE_DIR" .
else
  echo "ERROR: Invalid --mode '$MODE' (expected compose or native)" >&2
  exit 2
fi

if [[ ! -s "$DB_DUMP" ]]; then
  echo "ERROR: Database dump is empty: $DB_DUMP" >&2
  exit 1
fi
pg_restore --list "$DB_DUMP" > /dev/null
tar -tzf "$EV_TAR" > /dev/null

sha256sum "$DB_DUMP" > "${DB_DUMP}.sha256"
sha256sum "$EV_TAR" > "${EV_TAR}.sha256"

DB_SHA="$(awk '{print $1}' "${DB_DUMP}.sha256")"
EV_SHA="$(awk '{print $1}' "${EV_TAR}.sha256")"
DB_BYTES="$(wc -c < "$DB_DUMP" | tr -d ' ')"
EV_BYTES="$(wc -c < "$EV_TAR" | tr -d ' ')"

cat > "$MANIFEST" <<EOF
{
  "timestamp_utc": "${STAMP}",
  "mode": "${MODE}",
  "database_name": "${PG_DB}",
  "encryption_key_id": "${CLIENTVAULT_ENCRYPTION_KEY_ID:-unset}",
  "artifacts": {
    "database_dump": {
      "filename": "$(basename "$DB_DUMP")",
      "bytes": ${DB_BYTES},
      "sha256": "${DB_SHA}"
    },
    "evidence_archive": {
      "filename": "$(basename "$EV_TAR")",
      "bytes": ${EV_BYTES},
      "sha256": "${EV_SHA}"
    }
  },
  "recovery_reminder": "Ensure matching CLIENTVAULT_MFA_ENCRYPTION_KEY and CLIENTVAULT_ENCRYPTION_KEY_ID are restored independently from secrets vault."
}
EOF
chmod 0600 "$DB_DUMP" "$EV_TAR" "${DB_DUMP}.sha256" "${EV_TAR}.sha256" "$MANIFEST"

if [[ "$RETENTION_DAYS" -gt 0 ]]; then
  find "$BACKUP_ROOT" -mindepth 1 -maxdepth 1 -type d -mtime +"$RETENTION_DAYS" -exec rm -rf {} +
fi

echo "[backup] Verified backup complete: ${OUT_DIR}"
echo "[backup] DB dump (${DB_BYTES} bytes, sha256=${DB_SHA})"
echo "[backup] Evidence archive (${EV_BYTES} bytes, sha256=${EV_SHA})"
