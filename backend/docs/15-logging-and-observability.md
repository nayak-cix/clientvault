# Logging, Correlation Tracing, and Observability (Phase 2)

## 1. Request & Correlation ID Propagation (`app/core/middleware.py`)

`RequestContextMiddleware` executes on every HTTP request:
- Reads `X-Request-ID` and `X-Correlation-ID` (falling back to generated UUID v4 strings).
- Sanitizes incoming header values against `^[A-Za-z0-9_.-]{1,128}$` — malformed or newline-containing headers are discarded and replaced with fresh UUIDs to prevent log-injection attacks.
- Binds `request_id`, `correlation_id`, and optional sanitized `firm_id` into `ContextVar` storage (`app/core/logging.py`) for the duration of the request and resets them in `finally`.
- Returns `X-Request-ID` and `X-Correlation-ID` on all responses, including `413` and unhandled error responses.

## 2. Structured Logging & Secret Redaction (`app/core/logging.py`)

- **Formats**: `CLIENTVAULT_LOG_FORMAT=json` (single-line UTC JSON via `JsonLogFormatter`, default) or `text` (`TextLogFormatter`).
- **SensitiveDataFilter**: Applied at handler level to all `clientvault.*` loggers:
  - Scrubs sensitive dictionary/extra keys containing `password`, `passwd`, `secret`, `token`, `authorization`, `api_key`, `apikey`, `cookie`, `credential`, `private_key`, `database_url`, `redis_url`, `dsn`, or `connection_string` -> `[REDACTED]`.
  - Scrubs inline credential patterns in log messages, exception strings, and worker `error_summary` fields:
    - PostgreSQL/HTTP/Redis URLs (`postgresql+psycopg://user:pw@host/db` -> `postgresql+psycopg://***:***@host/db`, `redis://:pw@host` -> `redis://:***@host`).
    - `Bearer <token>` -> `Bearer [REDACTED]`.
    - Key-value assignments (`secret=...`, `password=...`) -> `key=[REDACTED]`.

## 3. Health & Diagnostic Observability (`app/observability/metrics.py`)

- `ObservabilityRegistry` maintains thread-safe counters (`health_checks_total`, `readiness_failures_total`) updated by `HealthService.get_readiness()`.
- `/api/v1/health/live` reports process liveness (`status: "alive"`).
- `/api/v1/health/ready` checks PostgreSQL (`SELECT 1`) and optional/required Redis (`PING`), returning `200` (`ready`) or `503` (`not_ready`) with sanitized dependency summaries (exception class names only, never DSNs or stack traces).
