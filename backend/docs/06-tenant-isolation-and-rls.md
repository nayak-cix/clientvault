# Tenant Isolation and Row-Level Security (RLS) Design

## 1. Isolation Architecture

ClientVault enforces tenant isolation at four independent layers:

1. **Application Session Binding (`backend/app/db/session.py`)**:
   - `tenant_session(session_factory, firm_id)` validates `isinstance(firm_id, uuid.UUID)`.
   - Opens an explicit transaction (`with session.begin():`) and executes:
     ```sql
     SELECT set_config('app.current_firm_id', :firm_id, true)
     ```
   - Passing `true` (`is_local = true`) binds `app.current_firm_id` strictly to the current PostgreSQL transaction; it resets automatically on `COMMIT` or `ROLLBACK`.
2. **Connection Pool Checkin Hygiene (`backend/app/db/session.py`)**:
   - `create_db_engine()` registers an `@event.listens_for(engine, "checkin")` listener (`_reset_tenant_context_on_checkin`).
   - Before a pooled connection returns to idle state, any open transaction is rolled back and `RESET app.current_firm_id` is executed, ensuring zero residual tenant GUC state across pooled checkouts.
3. **PostgreSQL Row-Level Security (`ENABLE` + `FORCE ROW LEVEL SECURITY`)**:
   - Enabled and forced across **24 tables** (see Section 2).
   - Evaluates `NULLIF(current_setting('app.current_firm_id', true), '')::uuid`:
     - When unset or `''`, `NULLIF` returns `NULL`; `firm_id = NULL` evaluates to `UNKNOWN` (falsy), denying all reads (`0` rows) and writes (`new row violates row-level security policy`).
     - When set to Firm A, Firm B rows are invisible to `SELECT`, `UPDATE` (`rowcount = 0`), and `DELETE` (`rowcount = 0`), and cross-tenant `INSERT` fails RLS `WITH CHECK`.
4. **Composite Foreign Keys `(firm_id, <fk_id>)`**:
   - Tenant parent tables expose `UNIQUE (firm_id, id)`.
   - Child tables reference parents via composite FKs `(firm_id, <child_fk>) -> (<parent>.firm_id, <parent>.id)`, blocking cross-tenant relational links with `IntegrityError` even if executed by a `SUPERUSER` / `BYPASSRLS` connection.

## 2. Table RLS Classification (All 27 Tables)

### Standard Strict Tenant Isolation (`20` tables + `firms`)
Policy: `FOR ALL USING (firm_id = NULLIF(current_setting('app.current_firm_id', true), '')::uuid) WITH CHECK (firm_id = NULLIF(current_setting('app.current_firm_id', true), '')::uuid)` (with `id` instead of `firm_id` on `firms`):
- `firms`
- `firm_memberships`
- `clients`
- `accounting_periods`
- `close_checklist_items`
- `chart_of_accounts`
- `financial_accounts`
- `transactions`
- `ledger_entries`
- `reconciliation_runs`
- `reconciliation_matches`
- `exceptions`
- `investigation_records`
- `documents`
- `evidence_links`
- `approval_decisions`
- `comments`
- `assignments`
- `background_jobs`
- `retention_policies`
- `deletion_records`

### Append-Only Tenant Isolation (`1` table)
- `audit_events`: `ENABLE` + `FORCE ROW LEVEL SECURITY` with `FOR SELECT` and `FOR INSERT` policies only (`firm_id = NULLIF(current_setting('app.current_firm_id', true), '')::uuid`). No `UPDATE` or `DELETE` policies exist, so even the table owner (`clientvault_migrator` when non-superuser) receives `rowcount = 0` on `UPDATE`/`DELETE`.

### Shared-or-Tenant Isolation (`2` tables)
- `roles` and `system_configurations`: `ENABLE` + `FORCE ROW LEVEL SECURITY` with four policies:
  - `SELECT`: `firm_id IS NULL OR firm_id = NULLIF(current_setting('app.current_firm_id', true), '')::uuid`
  - `INSERT` / `UPDATE` / `DELETE`: `firm_id IS NOT NULL AND firm_id = NULLIF(current_setting('app.current_firm_id', true), '')::uuid`
  - Prevents tenants from mutating or deleting global/system records (`firm_id IS NULL`).

### Global Non-Tenant Catalog & Identity Tables (`3` tables, RLS not enabled)
- `users`: Global authenticated identities; tenant authorization is resolved through `firm_memberships`.
- `permissions`: Global capability token catalog.
- `role_permissions`: Global role-to-permission join table.

## 3. Role Privilege Matrix

- **`clientvault_migrator`**: Owns schema/tables for Alembic migrations. Must be `NOSUPERUSER NOBYPASSRLS` during normal operation (temporary `SUPERUSER` is needed only if installing `pgcrypto` on initial bootstrap). Subject to `FORCE ROW LEVEL SECURITY` once demoted.
- **`clientvault_app`**: Runtime application role (`NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS`). Granted `USAGE ON SCHEMA public` and `SELECT, INSERT, UPDATE ON ALL TABLES IN SCHEMA public` (if present during migration), with `REVOKE UPDATE, DELETE ON audit_events` and `REVOKE DELETE ON firms, transactions, ledger_entries, approval_decisions, deletion_records` (note `DELETE` is never granted on any table).
