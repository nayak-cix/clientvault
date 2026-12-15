#!/usr/bin/env bash
set -euo pipefail

mode="${1:-api}"

case "$mode" in
  api)
    # Validate environment & fail fast before binding socket (never prints secret values)
    "${PYTHON_BIN:-python}" -c "from app.core.config import get_settings; s = get_settings(); print('Config validated:', s.safe_summary())"
    exec "${PYTHON_BIN:-python}" -m uvicorn app.main:create_app \
      --factory \
      --host "${CLIENTVAULT_BIND_HOST:-0.0.0.0}" \
      --port "${CLIENTVAULT_PORT:-8000}" \
      --workers "${CLIENTVAULT_UVICORN_WORKERS:-1}" \
      --timeout-graceful-shutdown 30 \
      --proxy-headers \
      --forwarded-allow-ips "${CLIENTVAULT_FORWARDED_ALLOW_IPS:-127.0.0.1}"
    ;;
  migrate)
    if [[ -z "${CLIENTVAULT_MIGRATOR_DATABASE_URL:-}" ]]; then
      echo "ERROR: CLIENTVAULT_MIGRATOR_DATABASE_URL must be set for migrations." >&2
      exit 1
    fi
    exec "${PYTHON_BIN:-python}" -m alembic upgrade head
    ;;
  *)
    exec "$@"
    ;;
esac
