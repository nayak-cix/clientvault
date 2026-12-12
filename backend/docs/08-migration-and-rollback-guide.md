# Migration and Rollback Guide

## 1. Prerequisites

- **PostgreSQL**: Version 15 (`pgcrypto` extension required for `gen_random_uuid()`).
- **Python Environment**: `backend/.venv` with `SQLAlchemy==2.0.36`, `alembic==1.14.0`, `psycopg[binary]==3.2.3`.
- **Configuration**: `backend/alembic.ini` resolves the database URL from `CLIENTVAULT_MIGRATOR_DATABASE_URL` (preferred) or `CLIENTVAULT_DATABASE_URL` via `backend/alembic/env.py`.

## 2. Role Bootstrap & Privilege Lifecycle

1. Ensure the target database exists and is owned by `clientvault_migrator`.
2. Ensure the least-privilege runtime role `clientvault_app` exists **before** running `upgrade head` so the migration's conditional `GRANT`/`REVOKE` block configures permissions automatically:
   ```sql
   CREATE ROLE clientvault_migrator LOGIN PASSWORD '<migrator-password>';
   CREATE ROLE clientvault_app LOGIN PASSWORD '<app-password>'
     NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
   CREATE DATABASE clientvault OWNER clientvault_migrator;
   ```
3. Because `20261209_0001_phase1_initial_schema.py` executes `CREATE EXTENSION IF NOT EXISTS pgcrypto`, either:
   - Pre-create `CREATE EXTENSION IF NOT EXISTS pgcrypto;` as a superuser (`postgres`), **or**
   - Temporarily grant `SUPERUSER` to `clientvault_migrator` during initial bootstrap and immediately demote afterwards:
     ```sql
     ALTER USER clientvault_migrator WITH NOSUPERUSER NOBYPASSRLS;
     ```

## 3. Running Forward Migrations (`upgrade`)

Run from `backend/`:

```bash
export CLIENTVAULT_MIGRATOR_DATABASE_URL="postgresql+psycopg://clientvault_migrator:<pw>@localhost:5432/clientvault"
./.venv/bin/python -m alembic -c alembic.ini current
./.venv/bin/python -m alembic -c alembic.ini upgrade head
```

### What `20261209_0001` Creates
1. Extension `pgcrypto`.
2. All 27 tables across Domains 1–18 with check constraints, composite FKs, and indexes.
3. Baseline RBAC seed (`_seed_rbac()`): 5 system roles, 14 permissions, and `role_permissions` mappings.
4. 5 PL/pgSQL trigger functions and 6 triggers (`trg_audit_events_immutable`, `trg_transactions_immutable`, `trg_ledger_entries_immutable`, `trg_exceptions_transition`, `trg_periods_transition`, `trg_documents_legal_hold`).
5. `ENABLE` + `FORCE ROW LEVEL SECURITY` and policies on 24 tables.
6. Least-privilege grants/revokes for `clientvault_app` (if role exists).

## 4. Offline SQL Generation (Review / Change Control)

```bash
./.venv/bin/python -m alembic -c alembic.ini upgrade head --sql > phase1_schema.sql
```

## 5. Rollback Procedure (`downgrade`)

> **Warning**: Rolling back `20261209_0001` to `base` drops all 27 Phase 1 tables and destroys all stored data. Take a verified `pg_dump` backup before running `downgrade` in any non-ephemeral environment.

Run from `backend/`:

```bash
./.venv/bin/python -m alembic -c alembic.ini downgrade base
```

### Deterministic Rollback Ordering in `downgrade()`
1. Drops all 6 triggers:
   - `trg_documents_legal_hold` on `documents`
   - `trg_periods_transition` on `accounting_periods`
   - `trg_exceptions_transition` on `exceptions`
   - `trg_ledger_entries_immutable` on `ledger_entries`
   - `trg_transactions_immutable` on `transactions`
   - `trg_audit_events_immutable` on `audit_events`
2. Drops all 5 PL/pgSQL trigger functions.
3. Drops all 27 tables in reverse dependency order (`deletion_records` -> `system_configurations` -> `background_jobs` -> `audit_events` -> `assignments` -> `comments` -> `approval_decisions` -> `evidence_links` -> `documents` -> `retention_policies` -> `investigation_records` -> `exceptions` -> `reconciliation_matches` -> `reconciliation_runs` -> `ledger_entries` -> `transactions` -> `financial_accounts` -> `chart_of_accounts` -> `close_checklist_items` -> `accounting_periods` -> `clients` -> `firm_memberships` -> `role_permissions` -> `permissions` -> `roles` -> `users` -> `firms`).
4. Leaves `pgcrypto` installed intentionally so shared extensions are not removed unexpectedly.
