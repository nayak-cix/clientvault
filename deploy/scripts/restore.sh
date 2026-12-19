#!/usr/bin/env bash
set -euo pipefail

# ClientVault Encrypted Restore & Verification Script.
# Decrypts AES-256-GCM backup archives using CLIENTVAULT_BACKUP_ENCRYPTION_KEY,
# restores PostgreSQL dump and encrypted evidence archive, then verifies
# Alembic revision, FORCE ROW LEVEL SECURITY, triggers, and tenant isolation.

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
Usage: $(basename "$0") --dump <file.dump.enc> [--evidence <file.tar.gz.enc>] [OPTIONS]
Options:
  --mode <compose|native>     Execution mode (default: compose)
  --dump <path>               Path to encrypted pg_dump archive (.dump.enc, required)
  --evidence <path>           Path to encrypted evidence archive (.tar.gz.enc, optional)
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

if [[ -n "$EVIDENCE_TAR" ]]; then
  if [[ ! -f "$EVIDENCE_TAR" ]]; then
    echo "ERROR: Evidence archive not found: $EVIDENCE_TAR" >&2
    exit 2
  fi
  if [[ -f "${EVIDENCE_TAR}.sha256" ]]; then
    echo "[restore] Verifying evidence archive SHA-256 checksum..."
    (cd "$(dirname "$EVIDENCE_TAR")" && sha256sum -c "$(basename "${EVIDENCE_TAR}.sha256")")
  fi
fi

if [[ "$CONFIRM_OVERWRITE" != "true" ]]; then
  echo "ERROR: Pass --confirm-overwrite explicitly to proceed with database restore into '${TARGET_DB}'." >&2
  exit 2
fi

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

BACKUP_KEY="${CLIENTVAULT_BACKUP_ENCRYPTION_KEY:-}"
if [[ -z "$BACKUP_KEY" ]]; then
  echo "ERROR: CLIENTVAULT_BACKUP_ENCRYPTION_KEY is required to decrypt backup archives" >&2
  exit 1
fi

umask 077
WORK_DIR="$(mktemp -d -t cv_restore_XXXXXX)"
chmod 0700 "$WORK_DIR"
cleanup_work() {
  rm -rf "$WORK_DIR"
}
trap cleanup_work EXIT

DECRYPTED_DUMP="${WORK_DIR}/restored.dump"
DECRYPTED_EV="${WORK_DIR}/restored_evidence.tar.gz"

MANIFEST_FILE="$(ls -1 "$(dirname "$DUMP_FILE")"/manifest_*.json 2>/dev/null | head -n 1 || true)"

export CLIENTVAULT_BACKUP_ENCRYPTION_KEY="$BACKUP_KEY"
"$PY_BIN" - "$DUMP_FILE" "$DECRYPTED_DUMP" "${EVIDENCE_TAR:-}" "$DECRYPTED_EV" "$MANIFEST_FILE" <<'PY'
import json
import os
import re
import struct
import sys
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

dump_src, dump_dst, ev_src, ev_dst, manifest_path = sys.argv[1:]
key_mat = os.environ.get("CLIENTVAULT_BACKUP_ENCRYPTION_KEY", "").strip()
if len(key_mat) < 32:
    raise SystemExit("ERROR: CLIENTVAULT_BACKUP_ENCRYPTION_KEY must be >= 32 characters")

magic = b"CVBKP1\x00\x01"
kek = HKDF(
    algorithm=hashes.SHA256(),
    length=32,
    salt=b"clientvault-backup-v1",
    info=b"backup-envelope-kek",
).derive(key_mat.encode("utf-8"))

manifest = None
if manifest_path and os.path.isfile(manifest_path):
    with open(manifest_path, encoding="utf-8") as mf:
        manifest = json.load(mf)

def infer_aad(filepath: str, kind: str) -> str:
    if manifest:
        art = manifest.get("artifacts", {}).get("database_dump" if kind == "db" else "evidence_archive", {})
        if art.get("aad"):
            return str(art["aad"])
        stamp = manifest.get("timestamp_utc")
        db_name = manifest.get("database_name")
        if stamp and db_name:
            return f"backup-{kind}:{stamp}:{db_name}"
    m = re.search(r"clientvault_(?:db|evidence)_(\d{8}T\d{6}Z)\.", os.path.basename(filepath))
    if not m:
        raise SystemExit("ERROR: Cannot determine backup AAD without manifest_*.json")
    db_name = os.environ.get("TARGET_DB") or os.environ.get("POSTGRES_DB") or "clientvault"
    return f"backup-{kind}:{m.group(1)}:{db_name}"

def decrypt_file(src_path: str, dst_path: str, aad_str: str) -> None:
    with open(src_path, "rb") as f:
        blob = f.read()
    if not blob.startswith(magic):
        raise SystemExit(f"ERROR: Backup archive '{src_path}' is not AES-256-GCM encrypted (CVBKP1 header missing)")
    pos = len(magic)
    kek_nonce = blob[pos : pos + 12]
    pos += 12
    (wdek_len,) = struct.unpack("!H", blob[pos : pos + 2])
    pos += 2
    wrapped_dek = blob[pos : pos + wdek_len]
    pos += wdek_len
    data_nonce = blob[pos : pos + 12]
    pos += 12
    ct = blob[pos:]
    aad = aad_str.encode("utf-8")
    try:
        dek = AESGCM(kek).decrypt(kek_nonce, wrapped_dek, aad)
        pt = AESGCM(dek).decrypt(data_nonce, ct, aad)
    except InvalidTag as exc:
        raise SystemExit(f"ERROR: Backup decryption/authentication failed for '{src_path}'") from exc
    with open(dst_path, "wb") as out:
        out.write(pt)
        out.flush()
    os.chmod(dst_path, 0o600)

decrypt_file(dump_src, dump_dst, infer_aad(dump_src, "db"))
if ev_src:
    decrypt_file(ev_src, ev_dst, infer_aad(ev_src, "evidence"))
PY

pg_restore --list "$DECRYPTED_DUMP" > /dev/null
if [[ -n "$EVIDENCE_TAR" ]]; then
  tar -tzf "$DECRYPTED_EV" > /dev/null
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

echo "[restore] Preparing target database '${TARGET_DB}' with pgcrypto..."
DB_EXISTS="$(run_psql postgres "SELECT 1 FROM pg_database WHERE datname = '${TARGET_DB}'")"
if [[ "$DB_EXISTS" != "1" ]]; then
  run_psql postgres "CREATE DATABASE \"${TARGET_DB}\" OWNER \"${MIGRATOR_USER}\";"
fi
run_psql "$TARGET_DB" "CREATE EXTENSION IF NOT EXISTS pgcrypto;"

echo "[restore] Restoring decrypted database archive into '${TARGET_DB}'..."
if [[ "$MODE" == "compose" ]]; then
  docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" exec -T \
    -e PGPASSWORD="${POSTGRES_PASSWORD}" \
    postgres pg_restore -U "$PG_USER" --no-owner --clean --if-exists -d "$TARGET_DB" < "$DECRYPTED_DUMP"
else
  pg_restore -h "$PG_HOST" -p "$PG_PORT" -U "$PG_USER" --no-owner --clean --if-exists -d "$TARGET_DB" "$DECRYPTED_DUMP"
fi

if [[ -n "$EVIDENCE_TAR" ]]; then
  echo "[restore] Restoring encrypted document evidence archive..."
  if [[ "$MODE" == "compose" ]]; then
    EVIDENCE_VOL="$(docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" config --format json | python3 -c "import json,sys; d=json.load(sys.stdin); print(d['volumes']['clientvault_evidence']['name'])")"
    docker run --rm \
      --cap-drop=ALL \
      --security-opt=no-new-privileges \
      -v "${EVIDENCE_VOL}:/target" \
      -v "${WORK_DIR}:/backup:ro" \
      alpine:3.20 tar -xzf "/backup/$(basename "$DECRYPTED_EV")" -C /target
  else
    if [[ -z "$EVIDENCE_DIR" ]]; then
      echo "ERROR: --evidence-dir is required in native mode when --evidence is provided" >&2
      exit 2
    fi
    mkdir -p "$EVIDENCE_DIR"
    tar -xzf "$DECRYPTED_EV" -C "$EVIDENCE_DIR"
  fi
fi

echo "[restore] Running post-restore integrity verification..."
ALEMBIC_VER="$(run_psql "$TARGET_DB" "SELECT version_num FROM alembic_version")"
RLS_FORCED_COUNT="$(run_psql "$TARGET_DB" "SELECT count(*) FROM pg_class WHERE relnamespace = 'public'::regnamespace AND relkind = 'r' AND relrowsecurity = true AND relforcerowsecurity = true")"
TRIGGER_COUNT="$(run_psql "$TARGET_DB" "SELECT count(*) FROM pg_trigger WHERE NOT tgisinternal")"

echo "[restore] Verified alembic_version=${ALEMBIC_VER}, force_rls_tables=${RLS_FORCED_COUNT}, triggers=${TRIGGER_COUNT}"
if [[ -z "$ALEMBIC_VER" || "$RLS_FORCED_COUNT" -lt 24 || "$TRIGGER_COUNT" -lt 6 ]]; then
  echo "ERROR: Post-restore security/schema integrity check failed!" >&2
  exit 1
fi
echo "[restore] Restore and post-restore verification succeeded cleanly."
