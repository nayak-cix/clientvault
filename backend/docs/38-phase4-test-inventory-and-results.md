# ClientVault Phase 4 — Test Inventory & Acceptance Results

## Acceptance Gate Counts (`2026-12-12`)

- **Command**: `backend/.venv/bin/python -m pytest -v -ra --tb=short backend/tests`
- **Database Runtime**: Native PostgreSQL 15.18 cluster (`pg_cluster` fixture, non-superuser `clientvault_app` + `clientvault_migrator`)
- **Redis / Docker Runtime**: Unavailable in host environment (`DOCKER:UNAVAILABLE`, `REDIS:UNAVAILABLE`); Phase 2/3.1 Redis rate-limiter tests run against Python in-memory/Lua test doubles.
- **Exact Counts**:
  - **Collected**: `50`
  - **Passed**: `50`
  - **Failed**: `0`
  - **Skipped**: `0`
  - **Errored**: `0`
  - **Warnings**: `1` (upstream Starlette/AnyIO `BlockingPortal` deprecation warning)
  - **Duration**: `94.10s`

## Phase 4 New Test Inventory (`7` tests)

| File | Test Function | Verified Scope |
| :--- | :--- | :--- |
| `test_phase4_clients_and_periods.py` | `test_client_management_lifecycle_idempotency_and_rbac` | Client creation, idempotency replay (`200`) vs conflict (`409`), RBAC (`auditor` `403`), cross-firm RLS denial (`404`), archival immutability (`409`), and `audit_events` |
| `test_phase4_clients_and_periods.py` | `test_period_lifecycle_overlap_protection_concurrency_and_rbac` | Period lifecycle, date checks, default overlap prevention, `ThreadPoolExecutor` overlap race `[201, 409]`, configurable overlap toggle, optimistic `version` conflict, partner `close:signoff` close/reopen |
| `test_phase4_clients_and_periods.py` | `test_phase4_idempotency_table_rls_and_cross_firm_isolation` | `idempotency_records` `ENABLE` + `FORCE ROW LEVEL SECURITY` catalog check and strict cross-firm SQL isolation |
| `test_phase4_transactions_and_documents.py` | `test_transactions_precision_idempotency_immutability_and_concurrent_posting` | `NUMERIC(18,4)` / ISO-4217 validation, period date bounds, idempotency replay/conflict, duplicate `external_transaction_ref`, draft edits, concurrent posting race `[200, 409]`, `LedgerEntry` creation, Phase 1 trigger immutability |
| `test_phase4_transactions_and_documents.py` | `test_document_registration_sanitization_security_and_evidence_links` | Document upload RBAC, traversal/MIME/size checks, `DocumentResponse` secret/storage-key stripping, cross-firm denial, transaction & exception `evidence-links` |
| `test_phase4_exceptions_and_reconciliations.py` | `test_exception_workflow_rbac_concurrency_and_activity_history` | Exception creation, filtering, cross-firm RLS denial, ownership assignment, note logging, controlled transitions across `preparer`/`senior`/`partner`, concurrent resolution race `[200, 409]`, activity timeline |
| `test_phase4_exceptions_and_reconciliations.py` | `test_reconciliation_runs_matches_concurrency_and_cross_firm_denial` | Idempotent run registration (normalized Decimal replay), cross-firm RLS denial, concurrent `queued -> running` race `[200, 409]`, recorded match transitioning `posted -> reconciled`, terminal run protection |

## Phase 1–3.1 Regression Results (`43/43` Passed)

All 15 Phase 1 tests (including `test_alembic_downgrade_and_clean_reupgrade` across `0001 -> 0004 -> base -> head`), all 13 Phase 2 tests, all 11 Phase 3 tests, and all 4 Phase 3.1 security hardening tests passed without modification.

## Preserved Final Pytest Summary

```text
50 passed, 1 warning in 94.10s (0:01:34)
```
