# ClientVault Phase 5.2 — Production Deployment & Operations Guide

This guide documents the production-oriented, firm-hosted deployment infrastructure for ClientVault on Linux servers using Docker Compose. Every command, file path, environment variable, and behavioral guarantee below corresponds directly to the implemented repository artifacts.

---

## 1. Architecture Overview

ClientVault runs as a hardened, segmented multi-container stack on a firm-managed Linux host:

```text
                       [ Optional Caddy TLS Proxy :80/:443 ]
                                  /             \
                         /*                      /api/v1/*
                        v                         v
[ clientvault_edge ]  frontend (:3000)         backend (:8000)  ---> Outbound HTTPS only
                      Next.js 14 standalone    FastAPI + Uvicorn     (OpenAI / Anthropic API)
                                                  |
[ clientvault_data ]  (internal-only bridge network; no public ports)
                       +------------+-------------+--------------+
                       |            |             |              |
                       v            v             v              v
                  postgres:15   clamav:1.4   [optional]      [optional]
                  (FORCE RLS)   (clamd:3310)  redis:7.4      ollama:0.5.7
```

Key architectural invariants:
- **External LLM API Primary**: Standard deployments use outbound HTTPS calls to OpenAI-compatible or Anthropic APIs; no local GPU or local LLM runtime is required.
- **Explicit Firm Consent**: External document transmission is disabled by default at both deployment and firm levels until explicitly authorized by a firm administrator via `PUT /api/v1/ai/policy`.
- **PostgreSQL Authoritative Queue**: `background_jobs` in PostgreSQL 15 remains the single authoritative job queue. No Celery or Redis job broker is required.
- **Fail-Closed Malware Gate**: Every uploaded document is streamed, verified by magic bytes, and scanned by `clamd` (`zINSTREAM`) before OCR or AI extraction can proceed.

---

## 2. Infrastructure Components

| Service | Image / Build | Profile | Network | Purpose |
| :--- | :--- | :--- | :--- | :--- |
| `postgres` | `postgres:15.10-alpine3.20` | Default | `clientvault_data` | Primary ACID store, `FORCE RLS`, `background_jobs`, audit trail |
| `migrate` | `backend/Dockerfile` (`migrate`) | Default (init) | `clientvault_data` | One-shot Alembic migrations (`0001..0005`) as `clientvault_migrator` |
| `clamav` | `clamav/clamav:1.4.1` | Default | `clientvault_data` | Persistent `clamd` TCP daemon (`3310`) + `freshclam` updates |
| `backend` | `backend/Dockerfile` (`api`) | Default | `clientvault_data`, `clientvault_edge` | FastAPI API, OCR (`tesseract` + `pdftoppm`), AV gate, AI orchestration |
| `frontend` | `Dockerfile.frontend` | Default | `clientvault_edge` | Next.js 14 standalone web portal (`node server.js`) |
| `redis` | `redis:7.4.2-alpine3.20` | `redis` (optional) | `clientvault_data` | Multi-worker atomic Lua authentication rate limiting & typed cache |
| `ollama` | `ollama/ollama:0.5.7` | `ollama` (optional) | `clientvault_data` | Optional local LLM inference (CPU or GPU via `docker-compose.gpu.yml`) |
| `proxy` | `caddy:2.8.4-alpine` | `proxy` (optional) | `clientvault_edge` | Optional TLS termination, security headers, unified routing |

---

## 3. Hardware Requirements

Based on measured Phase 5.1 / 5.2 host benchmarks (Python 3.11 + PostgreSQL 15.18 + ClamAV + Tesseract/Poppler + Next.js):

### Standard CPU-Only Deployment (External LLM API Primary — Recommended for SMB Firms)
- **CPU**: 4 vCPU cores minimum (x86_64 or arm64).
- **RAM**: 8 GiB minimum (`clamd` uses ~1.1–1.5 GiB for signature DB; PostgreSQL ~256–512 MiB; Backend ~256–512 MiB; Frontend ~128–256 MiB; headroom for Tesseract rasterization).
- **Disk**: 40 GiB SSD minimum (OS + container images ~5 GiB, ClamAV CVD DB ~150 MiB, PostgreSQL WAL/data + persistent document evidence + local backups).
- **GPU**: **Not required**.

### Optional Local Ollama Deployment (`--profile ollama`)
- **CPU-only small model (`gemma3:1b`)**: 4–8 CPU cores, 12 GiB RAM (measured ~2.6s warm JSON extraction on 4 CPU cores; larger 2B+ VLMs exceed 120s on CPU).
- **GPU-enabled (`docker-compose.gpu.yml`)**: NVIDIA GPU with >= 8 GiB VRAM, NVIDIA Container Toolkit installed, 16 GiB system RAM.

---

## 4. Installation Prerequisites

On the firm's Linux server (Ubuntu 22.04/24.04 LTS or Debian 12):
1. Docker Engine `24.0+` and Docker Compose `v2.20+` (`docker compose version`).
2. `openssl` (`openssl rand`) and `python3` (for `deploy/scripts/cv-ctl.sh` preflight checks).
3. Outbound HTTPS (`443`) access to:
   - Docker registries (during image pull/build),
   - `database.clamav.net` (for `freshclam` signature updates, unless using an internal mirror),
   - Configured external LLM API (`api.openai.com` or `api.anthropic.com`) if external AI is enabled.
4. No host-level `clamd`, `tesseract`, or `postgres` installation is required—all runtime dependencies are packaged inside containers.

---

## 5. Environment Configuration

Copy the production template and restrict permissions:

```bash
./deploy/scripts/cv-ctl.sh init-env
```

Or manually:

```bash
cp .env.example .env
chmod 600 .env
```

Critical production settings in `.env`:
- `CLIENTVAULT_ENV=production`
- `CLIENTVAULT_DOCS_ENABLED=false` (enforced by `AppSettings`; startup fails if `true` in production)
- `CLIENTVAULT_SESSION_COOKIE_SECURE=true` (enforced in production)
- `CLIENTVAULT_CORS_ORIGINS=["https://vault.yourfirm.com"]` (wildcard `*` forbidden)
- `CLIENTVAULT_TRUSTED_PROXY_CIDRS` and `CLIENTVAULT_FORWARDED_ALLOW_IPS` matching your reverse proxy subnet.

---

## 6. Secret Generation

Never use `CHANGE_ME`, `placeholder`, or `example-secret` values in staging or production (`AppSettings` rejects them at startup).

Generate independent high-entropy secrets:

```bash
# Database passwords (generate 3 distinct values)
openssl rand -base64 24 | tr -d '/+='

# MFA AES-256-GCM encryption key material (>= 32 chars, persistent across redeployments!)
openssl rand -base64 36

# Optional Redis password (if enabling --profile redis)
openssl rand -base64 24 | tr -d '/+='
```

> **CRITICAL — MFA Encryption Key Persistence**:
> `CLIENTVAULT_MFA_ENCRYPTION_KEY` and `CLIENTVAULT_ENCRYPTION_KEY_ID` derive the AES-256-GCM key used by `SecretBox` to encrypt `user_mfa_configs.encrypted_secret`. **Never regenerate or delete these values during container recreation or upgrades.** Store a sealed offline copy alongside your disaster recovery vault.

---

## 7. Docker Deployment

1. Initialize and edit `.env` (setting domain, CORS origin, and external LLM key if desired):
   ```bash
   ./deploy/scripts/cv-ctl.sh init-env
   ```
2. Validate prerequisites and Compose configuration:
   ```bash
   ./deploy/scripts/cv-ctl.sh preflight
   ```
3. Build and start the standard stack (`postgres`, `migrate`, `clamav`, `backend`, `frontend`):
   ```bash
   ./deploy/scripts/cv-ctl.sh up
   ```
   Optional profiles:
   - With TLS reverse proxy: `./deploy/scripts/cv-ctl.sh up proxy`
   - With Redis (multi-worker): `./deploy/scripts/cv-ctl.sh up redis`
   - With local Ollama: `./deploy/scripts/cv-ctl.sh up ollama`
4. Verify live health:
   ```bash
   ./deploy/scripts/cv-ctl.sh status
   ./deploy/scripts/cv-ctl.sh health
   ```

---

## 8. Database Migrations

- `deploy/postgres/init-roles.sh` runs once on initial empty `clientvault_pgdata` volume creation to provision:
  - `clientvault_migrator` (`NOSUPERUSER NOCREATEDB NOCREATEROLE`, owner of `clientvault` DB),
  - `clientvault_app` (`NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS`, least-privilege runtime role),
  - `pgcrypto` extension in `clientvault`.
- The `migrate` service executes `alembic upgrade head` using `CLIENTVAULT_MIGRATOR_DATABASE_URL` and exits before `backend` starts (`condition: service_completed_successfully`).
- All 24+ tenant tables enforce `ENABLE ROW LEVEL SECURITY` and `FORCE ROW LEVEL SECURITY` alongside immutable triggers on `audit_events`, `transactions`, `ledger_entries`, `document_ocr_results`, `extracted_fields`, and `extraction_corrections`.
- Manual migration run:
  ```bash
  ./deploy/scripts/cv-ctl.sh migrate
  ```

---

## 9. ClamAV Configuration

- The `clamav` container runs persistent `clamd` on internal port `3310` with persistent volume `clientvault_clamav_db` (`/var/lib/clamav`) and `freshclam` signature updates (`CLAMAV_NO_FRESHCLAMD=false`).
- `backend` connects via `HybridClamAVScanner` with `CLIENTVAULT_AV_REQUIRE_DAEMON=true`, `CLIENTVAULT_CLAMD_HOST=clamav`, `CLIENTVAULT_CLAMD_PORT=3310`, `CLIENTVAULT_AV_CONNECT_TIMEOUT_SECONDS=5.0`, `CLIENTVAULT_AV_TIMEOUT_SECONDS=60.0`, and `CLIENTVAULT_AV_MAX_SCAN_BYTES=52428800`.
- **Fail-Closed Guarantee**: If `clamd` is unreachable or returns an error/timeout, `scan_status` is set to `scan_unavailable` or `failed`, and `AiDocumentService` refuses to run OCR or AI extraction (`HTTP 403`). Infected files (`FOUND`) are rejected immediately (`HTTP 403`) and logged to `audit_events` (`document.malware_blocked`).

---

## 10. OCR and Poppler Configuration

- `backend/Dockerfile` installs `tesseract-ocr`, `tesseract-ocr-eng`, and `poppler-utils` (`pdftoppm`) directly in the runtime image.
- `CompositeOcrProvider` routes:
  - Digital PDFs, CSV, JSON, plain text, and XLSX through `DeterministicPdfAndTextOcrProvider` (zero external network calls).
  - Images (`PNG`, `JPEG`, `TIFF`) and PDFs with zero embedded text objects through `TesseractOcrProvider` (`pdftoppm -png -r <DPI> -l <max_pages>` + `tesseract -l <lang> --psm 6 tsv`).
- Configurable limits:
  - `CLIENTVAULT_OCR_LANGUAGE=eng`
  - `CLIENTVAULT_OCR_PDF_DPI=200` (valid `72..600`)
  - `CLIENTVAULT_OCR_TIMEOUT_SECONDS=30.0`
  - `CLIENTVAULT_MAX_DOCUMENT_PAGES=200`
  - `CLIENTVAULT_OCR_MAX_IMAGE_BYTES=52428800`
- Missing/corrupted inputs fail honestly with `0.0000` confidence and diagnostic warnings; text and confidence scores are never fabricated.

---

## 11. External LLM API Configuration

ClientVault supports provider-agnostic external inference via HTTPS:
- **OpenAI / OpenAI-compatible**:
  ```dotenv
  CLIENTVAULT_AI_PROVIDER=openai_compatible
  CLIENTVAULT_AI_ALLOW_EXTERNAL_PROVIDER=true
  CLIENTVAULT_AI_REQUIRE_FIRM_CONSENT=true
  CLIENTVAULT_EXTERNAL_AI_BASE_URL=https://api.openai.com
  CLIENTVAULT_EXTERNAL_AI_API_KEY=sk-...
  CLIENTVAULT_AI_EXTRACTION_MODEL=gpt-4o-mini
  CLIENTVAULT_AI_ANALYSIS_MODEL=gpt-4o-mini
  ```
- **Anthropic**:
  ```dotenv
  CLIENTVAULT_AI_PROVIDER=anthropic
  CLIENTVAULT_AI_ALLOW_EXTERNAL_PROVIDER=true
  CLIENTVAULT_AI_REQUIRE_FIRM_CONSENT=true
  CLIENTVAULT_ANTHROPIC_BASE_URL=https://api.anthropic.com
  CLIENTVAULT_ANTHROPIC_API_KEY=sk-ant-...
  CLIENTVAULT_AI_EXTRACTION_MODEL=claude-3-5-sonnet-latest
  CLIENTVAULT_AI_ANALYSIS_MODEL=claude-3-5-sonnet-latest
  ```
- Built-in safeguards:
  - Server-side HTTPS calls only (no keys in frontend or Git).
  - Bounded exponential backoff + `Retry-After` handling on HTTP `429`/`5xx`.
  - Consecutive-failure circuit breaker (`CLIENTVAULT_AI_CIRCUIT_BREAKER_THRESHOLD`, `CLIENTVAULT_AI_CIRCUIT_BREAKER_COOLDOWN_SECONDS`).
  - Input character bounds (`CLIENTVAULT_AI_MAX_INPUT_CHARS`) and secret/token redaction (`minimize_prompt_content`).
  - Token usage and USD cost accounting in `ObservabilityRegistry` and non-content metadata logs.

---

## 12. Provider Selection and Firm Consent

External document transmission enforces a **two-key authorization lock**:
1. **Deployment opt-in**: `CLIENTVAULT_AI_ALLOW_EXTERNAL_PROVIDER=true` in backend environment.
2. **Firm-level authorization**: Stored per tenant in `system_configurations` (`config_key='ai_external_transmission_policy'`) protected by `FORCE RLS`. Defaults to `external_ai_enabled: false`.

A firm administrator (`users:manage` or `retention:manage` permission) must explicitly inspect and authorize transmission:
- Inspect policy & exact data recipient: `GET /api/v1/ai/policy` and `GET /api/v1/ai/providers/status`
- Enable/revoke consent: `PUT /api/v1/ai/policy` (audited in `audit_events` as `ai.external_transmission_policy.updated`).

**No Silent Fallback**: By default `CLIENTVAULT_AI_FALLBACK_PROVIDER=none`. Even if an explicit fallback is configured, `ExplicitFallbackModelProvider` blocks fallback to an external API unless external authorization is active.

---

## 13. Optional Ollama Setup

To run local inference instead of (or as an explicit fallback for) an external API:
1. Start with the `ollama` profile (CPU-only, or add `-f docker-compose.gpu.yml` for NVIDIA GPU):
   ```bash
   ./deploy/scripts/cv-ctl.sh up ollama
   ```
2. Pull an approved model explicitly (no uncontrolled runtime downloads):
   ```bash
   docker compose exec ollama ollama pull gemma3:1b
   ```
3. Configure `.env`:
   ```dotenv
   CLIENTVAULT_AI_PROVIDER=ollama
   CLIENTVAULT_OLLAMA_BASE_URL=http://ollama:11434
   CLIENTVAULT_AI_EXTRACTION_MODEL=gemma3:1b
   CLIENTVAULT_AI_ANALYSIS_MODEL=gemma3:1b
   ```

---

## 14. Redis Architectural Decision

- **Authoritative Queue**: PostgreSQL `background_jobs` handles all document processing jobs (`execute_synchronously=True` or explicit `/api/v1/ai/jobs/{job_id}/execute`) with ACID savepoints, `FOR UPDATE` locking, and `FORCE RLS`. Redis **never** replaces `background_jobs`.
- **When Redis is NOT needed (Default)**: Single-worker firm deployments (`CLIENTVAULT_UVICORN_WORKERS=1`) operate securely with `InMemoryRateLimiter` (`CLIENTVAULT_RATE_LIMIT_REQUIRE_REDIS_IN_PROD=false`) without provisioning Redis.
- **When Redis IS enabled (`--profile redis`)**: Multi-worker production deployments (`CLIENTVAULT_UVICORN_WORKERS > 1`) require shared atomic Lua rate limiting (`HybridRateLimiter._ATOMIC_RATE_LIMIT_LUA`) across worker processes. In that topology, enable `--profile redis`, set `REDIS_PASSWORD`, configure `CLIENTVAULT_REDIS_URL`, and set `CLIENTVAULT_RATE_LIMIT_REQUIRE_REDIS_IN_PROD=true` (fail-closed on Redis outage). Redis runs password-authenticated, internal-network-only, with `maxmemory 256mb` and `maxmemory-policy noeviction`.

---

## 15. Backup and Restore

### Recovery Objectives (Recommended SMB Baseline)
- **RPO (Recovery Point Objective)**: `<= 24 hours` (daily automated backups) or `<= 6 hours` (4x daily cron for high-volume close weeks).
- **RTO (Recovery Time Objective)**: `<= 30 minutes` for full DB + evidence restore onto a clean host.
- **Retention**: 30 daily local snapshots (`BACKUP_RETENTION_DAYS=30`), plus encrypted off-host replication (e.g., `rclone`/`restic` to firm-controlled object storage).

### Creating a Backup
```bash
./deploy/scripts/cv-ctl.sh backup
```
Creates a timestamped directory under `CLIENTVAULT_BACKUP_DIR` (`0700` permissions) containing:
- `clientvault_db_<timestamp>.dump` (`pg_dump -Fc --no-owner`, verified with `pg_restore --list`)
- `clientvault_evidence_<timestamp>.tar.gz` (evidence volume archive, verified with `tar -tzf`)
- `.sha256` checksum files and `manifest_<timestamp>.json` (records `encryption_key_id` reference; contains zero passwords or key material).

### Restoring & Verifying (Test on Isolated DB First)
```bash
./deploy/scripts/cv-ctl.sh restore \
  --mode compose \
  --dump ./storage/backups/<STAMP>/clientvault_db_<STAMP>.dump \
  --evidence ./storage/backups/<STAMP>/clientvault_evidence_<STAMP>.tar.gz \
  --target-db clientvault_restore_verify \
  --confirm-overwrite
```
`restore.sh` validates SHA-256 digests, ensures `pgcrypto` is installed, runs `pg_restore --no-owner --clean --if-exists`, extracts evidence files, and verifies `alembic_version`, `>= 24` `FORCE ROW LEVEL SECURITY` tables, and `>= 6` immutability/lifecycle triggers.

**Key Recovery Requirement**: Restoring `clientvault_db` + `clientvault_evidence` is only complete once the exact `CLIENTVAULT_MFA_ENCRYPTION_KEY` and `CLIENTVAULT_ENCRYPTION_KEY_ID` from `.env` are restored from your offline secret backup.

---

## 16. Monitoring and Troubleshooting

- **Liveness**: `GET /api/v1/health/live` -> `200 {"status": "alive"}` (no external probes).
- **Readiness**: `GET /api/v1/health/ready` -> `200 {"status": "ready"}` or `503 {"status": "not_ready"}` with per-dependency status for `postgresql`, `redis`, `document_storage`, `background_jobs`, `clamav`, `ocr`, and `llm_provider`.
- **Frontend health**: `GET /api/health` -> `200 {"status": "ok"}`.
- **Logs**: Structured JSON logs (`CLIENTVAULT_LOG_FORMAT=json`) with `request_id`, `correlation_id`, and `SensitiveDataFilter` redaction (`./deploy/scripts/cv-ctl.sh logs backend`).

---

## 17. Upgrade and Rollback

### Safe Upgrade
```bash
./deploy/scripts/cv-ctl.sh upgrade
```
`upgrade` performs: (1) full pre-upgrade DB + evidence backup, (2) image rebuild, (3) `alembic upgrade head`, (4) rolling container recreation preserving persistent volumes, and (5) readiness verification.

### Rollback
1. Stop containers (`./deploy/scripts/cv-ctl.sh down` — never `down -v`).
2. Restore the pre-upgrade database dump and evidence archive using `restore.sh` if a migration must be reverted (or `alembic downgrade <rev>` when schema-compatible).
3. Check out the previous Git tag/commit and run `./deploy/scripts/cv-ctl.sh up`.

---

## 18. Security Considerations

- **Non-root containers**: `backend` and `frontend` execute as UID/GID `10001`.
- **Read-only rootfs & dropped capabilities**: `backend` and `frontend` run with `read_only: true`, `cap_drop: [ALL]`, `no-new-privileges:true`, and bounded `tmpfs`.
- **Network segmentation**: `postgres`, `clamav`, `redis`, and `ollama` are attached solely to internal network `clientvault_data` with zero host-exposed ports.
- **No privileged containers / no Docker socket**: Zero containers run privileged or mount `/var/run/docker.sock`.
- **Controls not applied & rationale**:
  - `postgres` and `clamav` containers do not set `read_only: true` on rootfs because their official entrypoints manage `/var/run/postgresql`, `/var/log/clamav`, and `/run/clamav` sockets during initialization; both retain `no-new-privileges:true` and internal-only network isolation.
  - `proxy` (Caddy) adds `NET_BIND_SERVICE` only (with all other capabilities dropped) to bind ports `80`/`443`.

---

## 19. Production Deployment Checklist

- [ ] `.env` generated with `chmod 600` and unique random passwords (`POSTGRES_PASSWORD`, `POSTGRES_MIGRATOR_PASSWORD`, `CLIENTVAULT_APP_DB_PASSWORD`).
- [ ] `CLIENTVAULT_MFA_ENCRYPTION_KEY` (>= 32 chars) and `CLIENTVAULT_ENCRYPTION_KEY_ID` backed up securely offline.
- [ ] `CLIENTVAULT_ENV=production`, `CLIENTVAULT_DOCS_ENABLED=false`, `CLIENTVAULT_SESSION_COOKIE_SECURE=true`.
- [ ] `CLIENTVAULT_CORS_ORIGINS` restricted to exact HTTPS firm domain(s).
- [ ] TLS reverse proxy (`--profile proxy` or upstream Nginx/Traefik) configured with valid TLS certificates.
- [ ] `CLIENTVAULT_AV_REQUIRE_DAEMON=true` verified against healthy `clamav` container.
- [ ] External LLM API key configured (if using AI enrichment) AND firm admin consent configured via `PUT /api/v1/ai/policy`.
- [ ] Automated daily `deploy/scripts/backup.sh` cron scheduled + encrypted off-host copy verified.
- [ ] Isolated restore test executed and verified with `deploy/scripts/restore.sh`.
