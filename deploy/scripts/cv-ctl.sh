#!/usr/bin/env bash
set -euo pipefail

# ClientVault Operations & Deployment CLI for Linux Servers.
# Validates prerequisites, prevents placeholder/insecure production startup,
# never deletes persistent volumes automatically, and never prints secrets.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
COMPOSE_FILE="${COMPOSE_FILE:-${REPO_ROOT}/docker-compose.yml}"
ENV_FILE="${ENV_FILE:-${REPO_ROOT}/.env}"
ENV_EXAMPLE="${REPO_ROOT}/.env.example"

usage() {
  cat <<EOF
ClientVault Operations CLI

Usage: $(basename "$0") <command> [args...]

Commands:
  init-env             Create .env from .env.example with generated secrets (idempotent; never overwrites)
  preflight            Validate Linux prerequisites, Docker Compose, and .env security invariants
  up [profiles...]     Validate config and start stack (optional profiles: redis ollama proxy)
  down                 Stop containers cleanly (preserves all persistent volumes)
  status               Show container status and live API/Frontend health checks
  health               Verify backend /live, /ready and frontend /api/health (non-zero on failure)
  migrate              Run Alembic database migrations cleanly
  backup               Run PostgreSQL + evidence storage backup
  restore <args...>    Run restore.sh with provided arguments
  logs [service]       Follow recent logs (last 100 lines)
  upgrade [profiles]   Backup -> rebuild images -> migrate -> restart -> verify readiness
EOF
}

require_cmd() {
  if ! command -v "$1" >/dev/null 2>&1; then
    echo "ERROR: Required command '$1' is not installed." >&2
    exit 1
  fi
}

cmd_init_env() {
  require_cmd openssl
  if [[ -f "$ENV_FILE" ]]; then
    echo "[init-env] ${ENV_FILE} already exists; refusing to overwrite or regenerate encryption keys."
    chmod 600 "$ENV_FILE"
    return 0
  fi
  cp "$ENV_EXAMPLE" "$ENV_FILE"
  chmod 600 "$ENV_FILE"

  local pg_pw mig_pw app_pw mfa_key doc_key bkp_key
  pg_pw="$(openssl rand -base64 24 | tr -d '/+=')"
  mig_pw="$(openssl rand -base64 24 | tr -d '/+=')"
  app_pw="$(openssl rand -base64 24 | tr -d '/+=')"
  mfa_key="$(openssl rand -base64 36 | tr -d '\n')"
  doc_key="$(openssl rand -base64 36 | tr -d '\n')"
  bkp_key="$(openssl rand -base64 36 | tr -d '\n')"

  python3 - "$ENV_FILE" "$pg_pw" "$mig_pw" "$app_pw" "$mfa_key" "$doc_key" "$bkp_key" <<'PY'
import sys
path, pg_pw, mig_pw, app_pw, mfa_key, doc_key, bkp_key = sys.argv[1:]
text = open(path, encoding="utf-8").read()
text = text.replace("CHANGE_ME_GENERATE_STRONG_PG_SUPERUSER_PASSWORD", pg_pw)
text = text.replace("CHANGE_ME_GENERATE_STRONG_MIGRATOR_PASSWORD", mig_pw)
text = text.replace("CHANGE_ME_GENERATE_STRONG_APP_DB_PASSWORD", app_pw)
text = text.replace("CHANGE_ME_GENERATE_AT_LEAST_32_BYTE_RANDOM_SECRET", mfa_key)
text = text.replace("CHANGE_ME_GENERATE_SEPARATE_32_BYTE_DOC_SECRET", doc_key)
text = text.replace("CHANGE_ME_GENERATE_SEPARATE_32_BYTE_BACKUP_SECRET", bkp_key)
open(path, "w", encoding="utf-8").write(text)
PY
  echo "[init-env] Created ${ENV_FILE} (mode 600) with unique generated database & MFA keys."
  echo "[init-env] Next: configure CLIENTVAULT_AI_PROVIDER and external LLM API key in ${ENV_FILE} if desired."
}

cmd_preflight() {
  require_cmd docker
  require_cmd python3
  if ! docker compose version >/dev/null 2>&1; then
    echo "ERROR: Docker Compose v2 plugin is required." >&2
    exit 1
  fi
  if [[ ! -f "$ENV_FILE" ]]; then
    echo "ERROR: ${ENV_FILE} not found. Run '$(basename "$0") init-env' first." >&2
    exit 1
  fi

  local perms
  perms="$(stat -c '%a' "$ENV_FILE")"
  if [[ "$perms" != "600" && "$perms" != "400" ]]; then
    echo "WARNING: ${ENV_FILE} permissions are ${perms}; tightening to 600."
    chmod 600 "$ENV_FILE"
  fi

  python3 - "$ENV_FILE" <<'PY'
import sys
env_path = sys.argv[1]
markers = ("change_me", "placeholder", "example-secret", "replace_me")
kv = {}
for line in open(env_path, encoding="utf-8"):
    s = line.strip()
    if not s or s.startswith("#") or "=" not in s:
        continue
    k, v = s.split("=", 1)
    kv[k.strip()] = v.strip()

required = [
    "POSTGRES_PASSWORD",
    "POSTGRES_MIGRATOR_PASSWORD",
    "CLIENTVAULT_APP_DB_PASSWORD",
    "CLIENTVAULT_MFA_ENCRYPTION_KEY",
    "CLIENTVAULT_DOCUMENT_ENCRYPTION_KEY",
    "CLIENTVAULT_BACKUP_ENCRYPTION_KEY",
    "CLIENTVAULT_ENCRYPTION_KEY_ID",
]
for key in required:
    val = kv.get(key, "")
    if not val:
        raise SystemExit(f"ERROR: Missing mandatory setting {key}")
    if any(m in val.lower() for m in markers):
        raise SystemExit(f"ERROR: Placeholder secret detected in {key}")

for key_len_var in (
    "CLIENTVAULT_MFA_ENCRYPTION_KEY",
    "CLIENTVAULT_DOCUMENT_ENCRYPTION_KEY",
    "CLIENTVAULT_BACKUP_ENCRYPTION_KEY",
):
    if len(kv.get(key_len_var, "")) < 32:
        raise SystemExit(f"ERROR: {key_len_var} must be >= 32 characters")

if kv.get("CLIENTVAULT_ENV") == "production":
    if kv.get("CLIENTVAULT_DOCS_ENABLED", "").lower() != "false":
        raise SystemExit("ERROR: CLIENTVAULT_DOCS_ENABLED must be false in production")
    if kv.get("CLIENTVAULT_ENCRYPTION_KEY_ID") == "local-dev-kms-key-v1":
        raise SystemExit("ERROR: Default local KMS key ID is forbidden in production")

print("[preflight] Environment validation passed (zero placeholders, keys formatted properly).")
PY

  docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" config --quiet
  echo "[preflight] Docker Compose configuration valid."
}

build_profile_args() {
  local args=()
  for prof in "$@"; do
    args+=("--profile" "$prof")
  done
  printf '%s\n' "${args[@]}"
}

cmd_up() {
  cmd_preflight
  local profile_args=()
  for prof in "$@"; do
    profile_args+=("--profile" "$prof")
  done
  mkdir -p "${REPO_ROOT}/storage/backups"
  docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" "${profile_args[@]}" up -d --build
  cmd_health
}

cmd_down() {
  require_cmd docker
  docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" --profile redis --profile ollama --profile proxy down
  echo "[down] Services stopped. Persistent volumes preserved."
}

cmd_health() {
  local backend_port frontend_port
  backend_port="$(grep -E '^BACKEND_PORT=' "$ENV_FILE" 2>/dev/null | cut -d= -f2 || echo 8000)"
  frontend_port="$(grep -E '^FRONTEND_PORT=' "$ENV_FILE" 2>/dev/null | cut -d= -f2 || echo 3000)"
  backend_port="${backend_port:-8000}"
  frontend_port="${frontend_port:-3000}"

  python3 - "$backend_port" "$frontend_port" <<'PY'
import json, sys, urllib.request
b_port, f_port = sys.argv[1], sys.argv[2]
for label, url in [
    ("backend-live", f"http://127.0.0.1:{b_port}/api/v1/health/live"),
    ("backend-ready", f"http://127.0.0.1:{b_port}/api/v1/health/ready"),
    ("frontend-health", f"http://127.0.0.1:{f_port}/api/health"),
]:
    try:
        with urllib.request.urlopen(url, timeout=5) as resp:
            body = json.loads(resp.read().decode("utf-8"))
            print(f"[health] {label}: HTTP {resp.status} ({body.get('status')})")
            if resp.status != 200:
                raise SystemExit(1)
    except Exception as exc:
        print(f"[health] {label}: FAILED ({type(exc).__name__})", file=sys.stderr)
        raise SystemExit(1)
PY
}

cmd_status() {
  require_cmd docker
  docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" ps
  cmd_health || true
}

cmd_migrate() {
  cmd_preflight
  docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" run --rm migrate
}

cmd_upgrade() {
  cmd_preflight
  echo "[upgrade] Step 1/4: Creating pre-upgrade backup..."
  "${SCRIPT_DIR}/backup.sh" --mode compose
  local profile_args=()
  for prof in "$@"; do
    profile_args+=("--profile" "$prof")
  done
  echo "[upgrade] Step 2/4: Building updated images..."
  docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" "${profile_args[@]}" build
  echo "[upgrade] Step 3/4: Running database migrations..."
  docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" run --rm migrate
  echo "[upgrade] Step 4/4: Restarting services cleanly..."
  docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" "${profile_args[@]}" up -d
  cmd_health
}

case "${1:-}" in
  init-env) shift; cmd_init_env "$@" ;;
  preflight) shift; cmd_preflight "$@" ;;
  up) shift; cmd_up "$@" ;;
  down) shift; cmd_down "$@" ;;
  status) shift; cmd_status "$@" ;;
  health) shift; cmd_health "$@" ;;
  migrate) shift; cmd_migrate "$@" ;;
  backup) shift; exec "${SCRIPT_DIR}/backup.sh" "$@" ;;
  restore) shift; exec "${SCRIPT_DIR}/restore.sh" "$@" ;;
  logs) shift; docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" logs --tail=100 -f "$@" ;;
  upgrade) shift; cmd_upgrade "$@" ;;
  *) usage; exit 1 ;;
esac
