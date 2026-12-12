# Configuration and Secrets Management (Phase 2)

## 1. Centralized Validation (`backend/app/core/config.py`)

`AppSettings` extends `pydantic_settings.BaseSettings` (`env_prefix="CLIENTVAULT_"`, `env_file=".env"`, `extra="ignore"`), validating all settings at startup before creating database pools or mounting routes.

### Key Configuration Variables

| Variable | Type / Constraints | Default | Notes |
|---|---|---|---|
| `CLIENTVAULT_ENV` | `development \| test \| staging \| production` | `development` | Enables environment-specific security invariants. |
| `CLIENTVAULT_DATABASE_URL` | `SecretStr` (`postgresql+psycopg://` or `postgresql://`) | `None` | Required at runtime/in `staging` & `production`; reused by `to_database_settings()`. |
| `CLIENTVAULT_MIGRATOR_DATABASE_URL` | `SecretStr` | `None` | Used only for Alembic migrations. |
| `DB_POOL_SIZE` / `DB_MAX_OVERFLOW` | `int` (`1..100` / `0..100`) | `10` / `10` | Accepts `DB_*` or `CLIENTVAULT_DB_*` aliases. |
| `DB_POOL_TIMEOUT_SECONDS` / `DB_POOL_RECYCLE_SECONDS` | `int` (`1..120` / `60..86400`) | `30` / `1800` | Pool exhaustion and connection recycling limits. |
| `CLIENTVAULT_REDIS_URL` | `SecretStr` (`redis://` or `rediss://`) | `None` | Optional unless `CLIENTVAULT_REDIS_REQUIRED=true`. |
| `CLIENTVAULT_REDIS_REQUIRED` | `bool` | `false` | If `true`, requires `CLIENTVAULT_REDIS_URL` and fails readiness when unreachable. |
| `CLIENTVAULT_CORS_ORIGINS` | `list[str]` (`http://` or `https://`) | `["http://localhost:3000"]` | Wildcard `*` rejected in `staging`/`production`. |
| `CLIENTVAULT_MAX_REQUEST_BODY_BYTES` | `int` (`1024..52428800`) | `1048576` (1 MiB) | Enforced by `RequestContextMiddleware`. |
| `CLIENTVAULT_DOCS_ENABLED` | `bool` | `true` | Must be `false` in `production`. |
| `CLIENTVAULT_ENCRYPTION_KEY_ID` | `str` | `local-dev-kms-key-v1` | Default local key rejected in `staging`/`production`. |

## 2. Environment-Specific Guardrails

When `CLIENTVAULT_ENV` is `staging` or `production`, `AppSettings` enforces:
1. `CLIENTVAULT_DATABASE_URL` must be present and must not contain placeholder markers (`CHANGE_ME`, `placeholder`, `example-secret`).
2. `CLIENTVAULT_CORS_ORIGINS` must not contain `"*"`.
3. `CLIENTVAULT_ENCRYPTION_KEY_ID` must not remain `"local-dev-kms-key-v1"`.
4. In `production`, `CLIENTVAULT_DOCS_ENABLED` must be `false` so OpenAPI/Swagger endpoints are disabled.

## 3. Secret Protection Rules

- `database_url`, `migrator_database_url`, and `redis_url` are typed as `SecretStr`, preventing accidental plaintext serialization in `repr()` or `safe_summary()`.
- `system_configurations` table retains Phase 1's `CHECK (is_secret = FALSE)`.
- `backend/.env.example` contains only template placeholders; `.env` files must never be committed.
- Sensitive patterns in logs and job error summaries are scrubbed via `app/core/logging.py`.
