# Phase 1 Test Inventory and Results

## 1. Test Harness Architecture (`backend/tests/conftest.py`)

- **Engine**: Native PostgreSQL 15 (`/usr/lib/postgresql/15/bin`) running an ephemeral, isolated cluster per pytest session (`pg_cluster` fixture) on an available localhost port with `timezone=UTC`.
- **Roles**:
  - `clientvault_migrator`: Runs `alembic upgrade head` (granted temporary `SUPERUSER` for `pgcrypto`, then demoted to `NOSUPERUSER NOBYPASSRLS` so `FORCE ROW LEVEL SECURITY` applies).
  - `clientvault_app`: `NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS` runtime role used by `app_engine` and `app_session_factory`.
- **Seeded Tenants (`seeded_tenants` fixture)**: Deterministic Firm A (`arbor-co`, `INR`) and Firm B (`beacon-llp`, `USD`) records across users, memberships, clients, periods, chart of accounts, financial accounts, transactions, exceptions, retention policies, and legal-hold documents.

## 2. Phase 1 Test Inventory (15 Tests Across 4 Modules)

### `backend/tests/test_phase1_schema_and_migrations.py`
1. `test_all_domain_tables_and_rls_enabled` — Verifies all 27 domain tables exist in `public` and all 24 tenant/shared tables have `relrowsecurity = true` and `relforcerowsecurity = true`.
2. `test_seeded_rbac_separation_of_duties` — Verifies 5 seeded system roles and confirms `staff_preparer` holds `exceptions:investigate` but lacks `exceptions:approve`, `adjustments:approve`, and `close:signoff`.
3. `test_check_constraints_currency_and_config_secrets` — Verifies ISO-4217 uppercase currency regex (`'inr'` rejected) and `system_configurations.is_secret = false` enforcement (`true` rejected).
4. `test_alembic_downgrade_and_clean_reupgrade` — Runs `alembic upgrade head` -> `downgrade base` -> `upgrade head` in an isolated database and verifies RBAC seed restoration.

### `backend/tests/test_phase1_tenant_isolation_and_rls.py`
5. `test_rls_denies_reads_and_writes_without_tenant_context` — Confirms 0 rows returned on `SELECT` and `ProgrammingError` on `INSERT` when `app.current_firm_id` is unset.
6. `test_cross_tenant_read_update_delete_blocked` — Confirms Firm A cannot `SELECT`, `UPDATE` (`rowcount = 0`), or `INSERT` Firm B records.
7. `test_composite_fk_blocks_cross_tenant_relationship_even_with_rls_disabled` — Connects as `postgres` superuser and verifies composite FK `(firm_id, client_id)` rejects linking Firm A to Firm B's client with `IntegrityError`.
8. `test_pooled_connection_does_not_leak_tenant_context` — Executes Firm A `tenant_session`, inspects raw pooled connection (GUC cleared, 0 rows visible), then runs Firm B `tenant_session`.

### `backend/tests/test_phase1_financial_integrity_and_concurrency.py`
9. `test_duplicate_transaction_import_prevented` — Verifies `(firm_id, financial_account_id, external_transaction_ref)` and `(firm_id, idempotency_key)` uniqueness reject duplicates.
10. `test_monetary_numeric_precision_and_immutable_posted_history` — Verifies `NUMERIC(18, 4)` `Decimal("1234567890.1234")` preservation, trigger block on updating posted amount, and explicit reversal transaction linkage (`reverses_transaction_id`).
11. `test_invalid_state_transitions_and_separation_of_duties` — Verifies `trg_exceptions_transition` blocks `open -> approved`, `approval_decisions` blocks self-approval, and `investigation_records` blocks `is_ai_advisory = false`.
12. `test_optimistic_concurrency_conflict_detection` — Verifies `version` increment on `exceptions` update causes a concurrent stale-version update to affect `0` rows.

### `backend/tests/test_phase1_audit_retention_and_backup.py`
13. `test_audit_event_immutable_for_app_and_migrator` — Verifies `clientvault_app` `UPDATE`/`DELETE` raises `ProgrammingError`, non-superuser `clientvault_migrator` under `FORCE RLS` affects `0` rows, and `postgres` superuser `DELETE` is blocked by `trg_audit_events_immutable`.
14. `test_legal_hold_and_retention_deletion_controls` — Verifies `trg_documents_legal_hold` blocks soft-deleting (`deleted_at`) a held document and `deletion_records` blocks self-approval.
15. `test_pg_dump_and_pg_restore_roundtrip` — Executes `pg_dump -Fc`, creates `pgcrypto` in `clientvault_restore_test`, runs `pg_restore --no-owner`, and verifies restored Firm A visibility via `clientvault_app` with `app.current_firm_id`.

## 3. Final Acceptance Gate Results

- **Command**: `backend/.venv/bin/python -m pytest -v -ra --tb=short backend/tests`
- **Database Target**: Ephemeral native PostgreSQL 15.18 (`/usr/lib/postgresql/15/bin`)
- **Execution Counts**:
  - **Collected**: `15`
  - **Passed**: `15`
  - **Failed**: `0`
  - **Skipped**: `0`
  - **Errored**: `0`
  - **Duration**: `44.97s`

### Complete Preserved Test Output

```text
============================= test session starts ==============================
platform linux -- Python 3.11.2, pytest-8.3.4, pluggy-1.7.0 -- /home/rajanya/ADMIN/Projects/clientvault/backend/.venv/bin/python
cachedir: .pytest_cache
rootdir: /home/rajanya/ADMIN/Projects/clientvault
collecting ... 
collected 15 items                                                             

backend/tests/test_phase1_audit_retention_and_backup.py::test_audit_event_immutable_for_app_and_migrator PASSED [  6%]
backend/tests/test_phase1_audit_retention_and_backup.py::test_legal_hold_and_retention_deletion_controls PASSED [ 13%]
backend/tests/test_phase1_audit_retention_and_backup.py::test_pg_dump_and_pg_restore_roundtrip PASSED [ 20%]
backend/tests/test_phase1_financial_integrity_and_concurrency.py::test_duplicate_transaction_import_prevented PASSED [ 26%]
backend/tests/test_phase1_financial_integrity_and_concurrency.py::test_monetary_numeric_precision_and_immutable_posted_history PASSED [ 33%]
backend/tests/test_phase1_financial_integrity_and_concurrency.py::test_invalid_state_transitions_and_separation_of_duties PASSED [ 40%]
backend/tests/test_phase1_financial_integrity_and_concurrency.py::test_optimistic_concurrency_conflict_detection PASSED [ 46%]
backend/tests/test_phase1_schema_and_migrations.py::test_all_domain_tables_and_rls_enabled PASSED [ 53%]
backend/tests/test_phase1_schema_and_migrations.py::test_seeded_rbac_separation_of_duties PASSED [ 60%]
backend/tests/test_phase1_schema_and_migrations.py::test_check_constraints_currency_and_config_secrets PASSED [ 66%]
backend/tests/test_phase1_schema_and_migrations.py::test_alembic_downgrade_and_clean_reupgrade PASSED [ 73%]
backend/tests/test_phase1_tenant_isolation_and_rls.py::test_rls_denies_reads_and_writes_without_tenant_context PASSED [ 80%]
backend/tests/test_phase1_tenant_isolation_and_rls.py::test_cross_tenant_read_update_delete_blocked PASSED [ 86%]
backend/tests/test_phase1_tenant_isolation_and_rls.py::test_composite_fk_blocks_cross_tenant_relationship_even_with_rls_disabled PASSED [ 93%]
backend/tests/test_phase1_tenant_isolation_and_rls.py::test_pooled_connection_does_not_leak_tenant_context PASSED [100%]

============================= 15 passed in 44.97s ==============================
```

## 4. Docker Verification Status

- **Docker Compose Live-Runtime Verification**: **BLOCKED BY ENVIRONMENT** (`docker info` failed: `/var/run/docker.sock: connect: no such file or directory`).
- **Native PostgreSQL 15 Verification**: Executed against local PostgreSQL 15.18 binaries under `/usr/lib/postgresql/15/bin`.
