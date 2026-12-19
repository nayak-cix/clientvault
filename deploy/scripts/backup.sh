#!/usr/bin/env bash
set -euo pipefail

# ClientVault Encrypted Backup Script:
# PostgreSQL (pg_dump -Fc) + Document Evidence Archive encrypted with AES-256-GCM (HKDF-SHA256).
# Fails closed if CLIENTVAULT_BACKUP_ENCRYPTION_KEY is missing, weak, or a placeholder.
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
PY_BIN="${CLIENTVAULT_PYTHON_BIN:-}"
if [[ -z "$PY_BIN" ]]; then
  if [[ -x "${REPO_ROOT}/backend/.venv/bin/python" ]]; then
    PY_BIN="${REPO_ROOT}/backend/.venv/bin/python"
  else
    PY_BIN="python3"
  fi
fi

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

WORK_DIR="$(mktemp -d -p "${OUT_DIR}" .work_XXXXXX)"
chmod 0700 "${WORK_DIR}"
cleanup_work() {
  rm -rf "$WORK_DIR"
}
trap cleanup_work EXIT

DB_DUMP_RAW="${WORK_DIR}/clientvault_db_${STAMP}.dump"
EV_TAR_RAW="${WORK_DIR}/clientvault_evidence_${STAMP}.tar.gz"
DB_ENC="${OUT_DIR}/clientvault_db_${STAMP}.dump.enc"
EV_ENC="${OUT_DIR}/clientvault_evidence_${STAMP}.tar.gz.enc"
MANIFEST="${OUT_DIR}/manifest_${STAMP}.json"

echo "[backup] Starting encrypted ClientVault backup (${STAMP}, mode=${MODE})"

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
    postgres pg_dump -U "$PG_USER" -Fc --no-owner "$PG_DB" > "$DB_DUMP_RAW"

  # Archive persistent evidence volume safely via a read-only mount
  EVIDENCE_VOL="$(docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" config --format json | python3 -c "import json,sys; d=json.load(sys.stdin); print(d['volumes']['clientvault_evidence']['name'])")"
  docker run --rm \
    --cap-drop=ALL \
    --security-opt=no-new-privileges \
    -v "${EVIDENCE_VOL}:/source:ro" \
    -v "${WORK_DIR}:/backup" \
    alpine:3.20 tar -czf "/backup/$(basename "$EV_TAR_RAW")" -C /source .
elif [[ "$MODE" == "native" ]]; then
  pg_dump -h "$PG_HOST" -p "$PG_PORT" -U "$PG_USER" -Fc --no-owner -f "$DB_DUMP_RAW" "$PG_DB"
  mkdir -p "$EVIDENCE_DIR"
  tar -czf "$EV_TAR_RAW" -C "$EVIDENCE_DIR" .
else
  echo "ERROR: Invalid --mode '$MODE' (expected compose or native)" >&2
  exit 2
fi

if [[ ! -s "$DB_DUMP_RAW" ]]; then
  echo "ERROR: Database dump is empty: $DB_DUMP_RAW" >&2
  exit 1
fi
pg_restore --list "$DB_DUMP_RAW" > /dev/null
tar -tzf "$EV_TAR_RAW" > /dev/null

# Fail-closed validation of backup encryption key (never fall back to plaintext backups)
BACKUP_KEY="${CLIENTVAULT_BACKUP_ENCRYPTION_KEY:-}"
if [[ -z "$BACKUP_KEY" ]]; then
  echo "ERROR: CLIENTVAULT_BACKUP_ENCRYPTION_KEY is required (never stores unencrypted backups)" >&2
  exit 1
fi

export CLIENTVAULT_BACKUP_ENCRYPTION_KEY="$BACKUP_KEY"
"$PY_BIN" - "$DB_DUMP_RAW" "$DB_ENC" "backup-db:${STAMP}:${PG_DB}" "$EV_TAR_RAW" "$EV_ENC" "backup-evidence:${STAMP}:${PG_DB}" <<'PY'
import os
import struct
import sys
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

key_mat = os.environ.get("CLIENTVAULT_BACKUP_ENCRYPTION_KEY", "").strip()
markers = ("change_me", "placeholder", "example-secret", "replace_me")
if len(key_mat) < 32 or any(m in key_mat.lower() for m in markers):
    raise SystemExit("ERROR: CLIENTVAULT_BACKUP_ENCRYPTION_KEY must be >= 32 non-placeholder chars")

magic = b"CVBKP1\x00\x01"
kek = HKDF(
    algorithm=hashes.SHA256(),
    length=32,
    salt=b"clientvault-backup-v1",
    info=b"backup-envelope-kek",
).derive(key_mat.encode("utf-8"))

def encrypt_file(src_path: str, dst_path: str, aad_str: str) -> None:
    with open(src_path, "rb") as f:
        plaintext = f.read()
    dek = os.urandom(32)
    kek_nonce = os.urandom(12)
    data_nonce = os.urandom(12)
    aad = aad_str.encode("utf-8")
    wrapped_dek = AESGCM(kek).encrypt(kek_nonce, dek, aad)
    ct = AESGCM(dek).encrypt(data_nonce, plaintext, aad)
    blob = magic + kek_nonce + struct.pack("!H", len(wrapped_dek)) + wrapped_dek + data_nonce + ct
    with open(dst_path, "wb") as out:
        out.write(blob)
        out.flush()
    os.chmod(dst_path, 0o600)

args = sys.argv[1:]
for idx in range(0, len(args), 3):
    encrypt_file(args[idx], args[idx + 1], args[idx + 2])
PY

# Remove plaintext intermediates immediately
rm -f "$DB_DUMP_RAW" "$EV_TAR_RAW"

sha256sum "$DB_ENC" > "${DB_ENC}.sha256"
sha256sum "$EV_ENC" > "${EV_ENC}.sha256"

DB_SHA="$(awk '{print $1}' "${DB_ENC}.sha256")"
EV_SHA="$(awk '{print $1}' "${EV_ENC}.sha256")"
DB_BYTES="$(wc -c < "$DB_ENC" | tr -d ' ')"
EV_BYTES="$(wc -c < "$EV_ENC" | tr -d ' ')"

cat > "$MANIFEST" <<EOF
{
  "timestamp_utc": "${STAMP}",
  "mode": "${MODE}",
  "database_name": "${PG_DB}",
  "encrypted": true,
  "encryption_algo": "AES-256-GCM",
  "encryption_key_id": "${CLIENTVAULT_ENCRYPTION_KEY_ID:-unset}",
  "artifacts": {
    "database_dump": {
      "filename": "$(basename "$DB_ENC")",
      "bytes": ${DB_BYTES},
      "sha256": "${DB_SHA}",
      "aad": "backup-db:${STAMP}:${PG_DB}"
    },
    "evidence_archive": {
      "filename": "$(basename "$EV_ENC")",
      "bytes": ${EV_BYTES},
      "sha256": "${EV_SHA}",
      "aad": "backup-evidence:${STAMP}:${PG_DB}"
    }
  },
  "recovery_reminder": "Ensure CLIENTVAULT_BACKUP_ENCRYPTION_KEY, CLIENTVAULT_DOCUMENT_ENCRYPTION_KEY, CLIENTVAULT_MFA_ENCRYPTION_KEY, and CLIENTVAULT_ENCRYPTION_KEY_ID are backed up independently."
}
EOF
chmod 0600 "$DB_ENC" "$EV_ENC" "${DB_ENC}.sha256" "${EV_ENC}.sha256" "$MANIFEST"

if [[ "$RETENTION_DAYS" -gt 0 ]]; then
  find "$BACKUP_ROOT" -mindepth 1 -maxdepth 1 -type d -mtime +"$RETENTION_DAYS" -exec rm -rf {} +
fi

echo "[backup] Verified encrypted backup complete: ${OUT_DIR}"
echo "[backup] Encrypted DB dump (${DB_BYTES} bytes, sha256=${DB_SHA})"
echo "[backup] Encrypted Evidence archive (${EV_BYTES} bytes, sha256=${EV_SHA})"
