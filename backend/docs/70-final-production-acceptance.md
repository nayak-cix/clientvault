# ClientVault — Final Production Acceptance Report

> **Date**: 2026-12-19  
> **Alembic Head**: `20261219_0014`  
> **Executive Verdict**: **CONDITIONAL PASS** *(NOT unconditional PRODUCTION ACCEPTED)*  
> **Why Not Unconditional?** Per the strict acceptance criterion, unconditional acceptance requires ALL technical, regression, live-integration, and professional accounting gates to pass with verifiable evidence. Technical implementation and the uninterrupted full-system regression suite **PASS** (`178/178` backend, `9/9` frontend, `tsc + next build` exit `0`). However, three external/offline gates remain genuinely uncompleted and are reported explicitly without fabrication:
> 1. **ESLint (`DEF-008`) & Browser DOM Runner (`FX-AUD-015`)**: `BLOCKED` offline (packages absent; no sandbox network).
> 2. **Live Production Integrations**: `BLOCKED` (no live `clamd`, S3/object storage, Redis, production LLM/OCR endpoints, TLS termination, or secrets manager/KMS available in this environment).
> 3. **IAS 21 Professional Accounting Sign-Off**: `PENDING EXTERNAL SIGN-OFF` (validation package complete at [71-ias21-professional-signoff-package.md](71-ias21-professional-signoff-package.md)).

---

## 1. Gate Summary Matrix

| Gate | Verdict | Evidence Summary |
|---|---|---|
| **Technical Defect Closure** | **PASS** | All critical, high, and medium actionable technical defects resolved (`34` Resolved, `3` closed by explicit design/safety decision, `0` critical/high open). |
| **Uninterrupted Full Backend Regression** | **PASS** | `cd backend && .venv/bin/python -m pytest tests/ -q` → **`178 passed, 0 failed, 0 skipped, 1 warning in 973.37s (exit 0)`**. |
| **Frontend Unit / Contract / Build** | **PASS** | `node --test tests-frontend/*.test.mjs` → **`9 passed, 0 failed` (`7104.32ms`)**; `npx tsc --noEmit && npm run build` → **`exit 0`**, `11/11` routes built (includes new `FxAccountingPanel` at `/dashboard?view=fx`). |
| **ESLint (`DEF-008`)** | **BLOCKED** | `eslint` and `eslint-config-next` absent from `package.json`, `node_modules/.bin/`, and `~/.npm/_npx`; `.eslintrc.json` missing; offline sandbox cannot run `npm install`. |
| **Interactive Browser DOM Tests (`FX-AUD-015`)** | **PARTIAL / BLOCKED** | Node API/CSRF/Idempotency/`BigInt`/component-mount tests pass (`9/9`); Playwright/React Testing Library not installed offline. |
| **Migration, Security, RLS, Backup & Recovery** | **PASS** | Verified inside the uninterrupted `178/178` PG15 run (`upgrade head -> downgrade base -> upgrade head`, non-superuser `clientvault_migrator` `FORCE RLS`, `init-roles`, `pg_dump`/`pg_restore`, `audit_events` concurrency, legacy Phase 4 + MC-02A/B + RAG + Tools `ClientAccessGrant` ABAC, security headers, CORS `Idempotency-Key`). |
| **Live Production Integrations** | **BLOCKED** | See Section 4 table for exact per-service status. |
| **IAS 21 Professional Accounting Sign-Off** | **PENDING EXTERNAL SIGN-OFF** | Complete package at [71-ias21-professional-signoff-package.md](71-ias21-professional-signoff-package.md). No professional review/signature fabricated. |

---

## 2. Final Closure Status of Remaining Defects

See full 45-item register in [DEFECT_REGISTER.md](DEFECT_REGISTER.md):
- **Resolved in Final Workstream**:
  - `FX-AUD-011` (`backend/app/ai/extraction.py`): Added unambiguous European dot-thousands + comma-decimal parsing (`1.250,00`, `€1.234.567,89`, `-EUR 12.345,67`, `(1.500,25)`) alongside `_UNAMBIGUOUS_SYMBOL_TO_ISO` extraction, preserving strict rejection of `"1,23"` and `"1.2.3"`.
  - `FX-AUD-014` (`components/clientvault-portal/FxAccountingPanel.tsx`, `PortalShell.tsx`, `WorkbenchData.ts`, `lib/api.ts`): Built and mounted the live IAS 21 FX Policy & Functional-Currency Journals panel under `/dashboard?view=fx` wired to real `/api/v1` endpoints with zero fabricated demo FX rates.
- **Closed by Explicit Design Decision / Safety Constraint**:
  - `FX-AUD-005`: Reciprocal quote `409 Conflict` (`abs(direct * inverse - 1) > 0.01`) and `72h`/`24h` staleness SLAs enforced; append-only `fx_rates` registration intentionally not blocked across other clients' closed periods.
  - `FX-AUD-009`: `NUMERIC(18,4)` / `decimal_places=4` is a test-locked contract (`test_phase4_transactions_and_documents.py:243-253` requires `12345.6789` accepted and `10.12345` rejected); `0dp` currencies (`JPY`) strictly reject fractional minor units; `quantize_for_currency` applies ISO minor-unit rounding on FX postings.
  - `IAS21-AUD-007`: Equity presentation translation intentionally queries `entry_date` spot rate for `(func_cur -> pres_cur)` because `LedgerEntry.historical_fx_rate_id` stores `(tx_ccy -> func_cur)`.
- **Partially Resolved (Offline Tooling)**: `FX-AUD-015` (backend adversarial + frontend contract/`BigInt`/mount tests pass; browser DOM runner absent offline).
- **Open Low / Deferred Trade-offs**: `DEF-001` (pytest CWD), `DEF-003` (bounded dense scan vs `pgvector`), `DEF-006` (explicit `/resume` vs worker auto-dispatch), `DEF-007` (deterministic eval mode), `MC-01-08` (no silent multi-hop triangulation; illustrative marketing INR demo figures).
- **Blocked (Offline)**: `DEF-008` (`eslint` / `eslint-config-next`).

---

## 3. Exact Full-System Regression Evidence

| Command | Exit Code | Exact Result | Duration |
|---|---|---|---|
| `cd backend && .venv/bin/python -m pytest tests/ -q` | `0` | **`178 passed, 1 warning`** *(0 failed, 0 skipped)* | `973.37s` (`16m 13s`) |
| `node --test tests-frontend/mc01f-currency.test.mjs tests-frontend/phase5-api-client.test.mjs tests-frontend/fx-accounting-and-precision.test.mjs` | `0` | **`9 passed, 0 failed`** | `7104.32ms` |
| `npx tsc --noEmit && npm run build` | `0` | **Compiled cleanly, 11/11 pages generated** (`/dashboard` 137 kB) | `2m 51s` |
| `npm run lint` (`eslint`) | **BLOCKED** | Not executed: `eslint` / `eslint-config-next` / `.eslintrc.json` absent offline | — |

*(Note: Single deprecation warning in backend suite is Starlette/AnyIO `anyio.abc.BlockingPortal` alias inside `.venv/lib/python3.11/site-packages/starlette/testclient.py:40`.)*

---

## 4. Live Production Integration Validation Status

No mocks or local simulations are substituted as live production evidence.

| Integration | Status | Observed Evidence / Exact External Requirement |
|---|---|---|
| **ClamAV** | **BLOCKED** *(daemon)* | `clamscan 1.4.6` binary smoke test exited `0` (`OK`; DB dated `2026-12-07`, >7 days old warning). However, `clamd` daemon is **not running** (`/var/run/clamav` missing), and `.env` sets `CLIENTVAULT_AV_REQUIRE_DAEMON=true`. **Requirement**: Start production `clamd` + `freshclam` updates and test EICAR/timeout/fail-closed scan path against the live socket/TCP daemon. |
| **S3 / Object Storage** | **BLOCKED** | No S3/bucket/MinIO/AWS config keys in `.env`; no `aws`/`minio` CLI installed. **Requirement**: Provision bucket + IAM least-privilege role, wire S3 credentials/adapter, verify upload/download/delete/permission-denied/retry. |
| **Redis** | **BLOCKED** | `CLIENTVAULT_REDIS_URL` is empty; no `redis-server` or `redis-cli` installed. **Requirement**: Provision TLS-enabled Redis with `REDIS_PASSWORD`, verify rate-limiting and worker queue failover/reconnect behavior. |
| **Production LLM Endpoints** | **BLOCKED** | `CLIENTVAULT_AI_PROVIDER=disabled`, `CLIENTVAULT_ANTHROPIC_API_KEY` empty, `CLIENTVAULT_EXTERNAL_AI_API_KEY` empty, `ollama serve` not running (`CLIENTVAULT_OLLAMA_BASE_URL=http://ollama:11434`). **Requirement**: Configure authorized provider credentials (or running Ollama host with pulled models), firm AI consent, timeout/retry/circuit-breaker live probe. |
| **Production OCR Endpoints** | **BLOCKED** | `CLIENTVAULT_OCR_PROVIDER=auto`; `pdftoppm` installed, `tesseract` **not installed**; no remote OCR daemon configured. **Requirement**: Deploy Tesseract (or approved OCR API) and validate live multi-page scanned PDF extraction and timeout handling. |
| **TLS, Managed Secrets & Session Cookies** | **BLOCKED** *(live infra)* | Config flags verified in `.env`: `CLIENTVAULT_ENV=production`, `CLIENTVAULT_SESSION_COOKIE_SECURE=true`, `CLIENTVAULT_DOCS_ENABLED=false`, `CLIENTVAULT_AV_REQUIRE_DAEMON=true`. However, `CLIENTVAULT_DOMAIN=localhost` and no live TLS cert/proxy or external KMS/secrets manager is connected. **Requirement**: Terminate HTTPS with valid cert, inject secrets from KMS/Vault, verify `Set-Cookie: Secure; HttpOnly; SameSite` over real HTTPS. |

---

## 5. IAS 21 Professional Accounting Sign-Off Status

**Gate Status**: **PENDING EXTERNAL SIGN-OFF**.  
Complete review dossier prepared at [71-ias21-professional-signoff-package.md](71-ias21-professional-signoff-package.md), covering functional-currency policy, CoA monetary/non-monetary classification, initial recognition & historical rates, period-end revaluation, realized/unrealized FX & reversal/settlement accounting, P&L vs. OCI rules, presentation translation & consolidation limitations, test evidence, and blank external sign-off table.

---

## 6. Deployment Prerequisites & Remaining Risks

1. **Pre-Cutover Infrastructure**: Provision production PostgreSQL 15 (`alembic upgrade head` → `20261219_0014` as `clientvault_migrator`; app runs as `clientvault_app`), TLS reverse proxy, managed secrets/KMS, live `clamd` + updated signature DB, Redis, S3/object storage, OCR engine, and authorized LLM provider (if AI enabled).
2. **Connected CI Pipeline**: Install `eslint` + `eslint-config-next` (`DEF-008`) and optionally Playwright/RTL for interactive browser DOM tests (`FX-AUD-015`).
3. **Accounting Onboarding**: Obtain external qualified accountant sign-off (`71-ias21-professional-signoff-package.md`) per client entity for `functional_currency`, legacy `chart_of_accounts` monetary classification (safely defaulted to `unclassified`), `revaluation_reversal_policy`, `max_rounding_residual_abs`, and `require_revaluation_before_close` (`D9`).
4. **Remaining Known Risks**:
   - External live-service latency, auth failures, and recovery curves remain unmeasured until staging/prod integration validation completes.
   - Statutory consolidation items outside current scope (intercompany eliminations, NCI, IAS 29 restatement, goodwill at closing rate, disposal CTA recycling) require manual accounting processes.
   - `DEF-003` bounded dense RAG scan (`2000` candidates) will need `pgvector` HNSW if single-tenant corpora grow substantially.

---

*This concludes the final planned ClientVault production-readiness workstream. No further roadmap phases or remediation cycles are proposed.*
