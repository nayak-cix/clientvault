# Database Architecture and Audit Design

## 1. Architectural Overview

ClientVault Phase 1 implements a multi-tenant PostgreSQL 15 database layer managed through **SQLAlchemy 2.0.36** ORM models and **Alembic 1.14.0** migrations with **psycopg 3.2.3**.

### Core Modules
- `backend/app/db/base.py`: Defines `Base` (`DeclarativeBase`) with deterministic constraint naming (`POSTGRES_NAMING_CONVENTION`), `UUIDPrimaryKeyMixin` (`gen_random_uuid()`), `TimestampMixin` (UTC-aware `created_at`/`updated_at`), and `CreatedAtMixin` (append-only `created_at`).
- `backend/app/db/config.py`: Loads immutable `DatabaseSettings` strictly from environment variables (`CLIENTVAULT_DATABASE_URL`, `CLIENTVAULT_MIGRATOR_DATABASE_URL`, pool limits, configurable storage backend/paths, and external KMS key identifier reference). Raises `RuntimeError` if `CLIENTVAULT_DATABASE_URL` is absent when required.
- `backend/app/db/session.py`: Provides `create_db_engine()`, `engine_from_settings()`, and `tenant_session()`. Configures SQLAlchemy connection pooling (`pool_size=10`, `max_overflow=10`, `pool_timeout=30`, `pool_recycle=1800`, `pool_pre_ping=True`) and registers a `checkin` event listener executing `RESET app.current_firm_id`.
- `backend/app/db/models/`:
  - `tenant.py`: `Firm`, `User`, `Role`, `Permission`, `RolePermission`, `FirmMembership`
  - `accounting.py`: `Client`, `AccountingPeriod`, `CloseChecklistItem`, `ChartOfAccount`, `FinancialAccount`, `Transaction`, `LedgerEntry`
  - `operations.py`: `ReconciliationRun`, `ReconciliationMatch`, `ExceptionRecord`, `InvestigationRecord`, `Document`, `EvidenceLink`, `ApprovalDecision`, `Comment`, `AssignmentRecord`
  - `governance.py`: `AuditEvent`, `BackgroundJob`, `SystemConfiguration`, `RetentionPolicy`, `DeletionRecord`

## 2. Transaction & Session Lifecycle

```text
Application Caller
  └─> with tenant_session(session_factory, firm_id):
        1. Validates isinstance(firm_id, uuid.UUID)
        2. Opens SQLAlchemy Session and begins ACID transaction (`with session.begin():`)
        3. Executes parameterized `SELECT set_config('app.current_firm_id', :firm_id, true)`
           -> `is_local = true` binds the GUC strictly to the current transaction
        4. Executes tenant-scoped SQL/ORM operations under PostgreSQL RLS
        5. On exit: commits (or rolls back on exception), automatically clearing local GUC
        6. `finally: session.close()` returns DBAPI connection to pool
        7. SQLAlchemy `checkin` hook runs `RESET app.current_firm_id` as defense-in-depth
```

## 3. Database-Enforced Triggers & State Machines

Five PL/pgSQL trigger functions enforce domain invariants directly in PostgreSQL (`20261209_0001_phase1_initial_schema.py`):

1. **`cv_prevent_audit_mutation()` -> `trg_audit_events_immutable`** (`BEFORE UPDATE OR DELETE ON audit_events`):
   - Unconditionally raises `audit_events are append-only and immutable` for all database roles, including `SUPERUSER` and `BYPASSRLS`.
2. **`cv_enforce_financial_immutability()` -> `trg_transactions_immutable`, `trg_ledger_entries_immutable`** (`BEFORE UPDATE OR DELETE`):
   - Blocks all `DELETE` operations on `transactions` and `ledger_entries` (corrections must use explicit reversal rows referencing `reverses_transaction_id` or `reverses_entry_id`).
   - On `transactions` with prior status in `('posted', 'reconciled', 'reversed')`, blocks modifications to `amount`, `currency`, `direction`, `transaction_date`, `external_transaction_ref`, `raw_payload_hash`, and `financial_account_id`.
   - On `ledger_entries` with prior status in `('posted', 'reversed')`, blocks modifications to `debit_amount`, `credit_amount`, `currency`, `entry_date`, and `gl_account_id`.
3. **`cv_enforce_exception_transition()` -> `trg_exceptions_transition`** (`BEFORE UPDATE ON exceptions`):
   - Enforces the directed exception lifecycle:
     - `open` -> `evidence_requested`, `reviewed`, `escalated`, `dismissed`
     - `evidence_requested` -> `open`, `reviewed`, `escalated`, `dismissed`
     - `reviewed` -> `approved`, `escalated`, `evidence_requested`, `dismissed`
     - `escalated` -> `reviewed`, `approved`, `resolved`, `dismissed`
     - `approved` -> `resolved`
     - `resolved`, `dismissed` -> terminal (no transitions permitted)
   - Automatically sets `NEW.version = OLD.version + 1` and `NEW.updated_at = timezone('UTC', now())`.
4. **`cv_enforce_period_transition()` -> `trg_periods_transition`** (`BEFORE UPDATE ON accounting_periods`):
   - Prevents a `closed` period from transitioning to any status other than `reopened`.
   - Requires non-empty `reopened_reason` when transitioning to `reopened`.
   - Requires `closed_by_membership_id` when transitioning to `closed`.
   - Automatically sets `NEW.version = OLD.version + 1` and `NEW.updated_at = timezone('UTC', now())`.
5. **`cv_enforce_document_legal_hold()` -> `trg_documents_legal_hold`** (`BEFORE UPDATE OR DELETE ON documents`):
   - Blocks `DELETE` if `OLD.legal_hold = true`.
   - Blocks `UPDATE` setting `NEW.deleted_at IS NOT NULL` if `OLD.legal_hold = true`.

## 4. Audit Trail Design

`audit_events` captures tenant-scoped state transitions and governance actions:
- **Actor attribution**: `firm_id`, `actor_user_id`, `actor_membership_id` (composite FK to `firm_memberships`), `actor_role`.
- **Target & lineage**: `action`, `entity_type`, `entity_id`, `previous_state_ref` (`JSONB`), `new_state_ref` (`JSONB`), `evidence_refs` (`JSONB` array), `correlation_id`, `request_id`, `occurred_at`.
- **Cryptographic hash-chain fields**: `prev_event_hash` (nullable for chain genesis, 64-char lowercase hex SHA-256) and `event_hash` (non-null 64-char lowercase hex SHA-256), validated by `ck_audit_events_event_hash_sha256` and `ck_audit_events_prev_hash_sha256`.
  - *Phase 1 boundary*: PostgreSQL enforces column format and append-only immutability; computing canonical JSON hashes and linking `prev_event_hash` is an application service responsibility in Phase 2.
- **Layered immutability**:
  1. `REVOKE UPDATE, DELETE ON audit_events FROM clientvault_app;` (and `DELETE` is never granted to `clientvault_app`).
  2. RLS on `audit_events` defines only `FOR SELECT` and `FOR INSERT` policies (`FORCE ROW LEVEL SECURITY` blocks `UPDATE`/`DELETE` even for table owner `clientvault_migrator` when non-superuser).
  3. `trg_audit_events_immutable` blocks `UPDATE`/`DELETE` even for superusers / `BYPASSRLS`.

## 5. Seeded RBAC Model

Migration `20261209_0001` seeds 5 system roles (`is_system = true`, `firm_id = NULL`), 14 atomic permissions, and `role_permissions` mappings enforcing separation of duties:

| Role (`code`) | Permissions Count | Key Separation-of-Duties Boundary |
|---|---|---|
| `firm_admin` | 14 (all seeded) | Includes `users:manage`, `retention:manage`, and governance controls |
| `partner_approver` | 12 | Holds `exceptions:approve`, `adjustments:approve`, `close:signoff` (no `retention:manage` / `users:manage`) |
| `senior_accountant` | 9 | Can investigate, assign, review, and run reconciliation; cannot approve exceptions/adjustments or close periods |
| `staff_preparer` | 5 | Can read/investigate exceptions, read reconciliation, upload/read documents; no review, assign, approve, or audit read rights |
| `read_only_auditor` | 4 | Read-only across `exceptions:read`, `reconciliation:read`, `documents:read`, `audit:read` |
