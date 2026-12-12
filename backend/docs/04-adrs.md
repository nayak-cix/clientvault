# Architecture Decision Records (ADRs)

This file records the architectural decisions implemented in ClientVault Phase 1.

---

## ADR-001: Shared-Database Multi-Tenancy with PostgreSQL Row-Level Security (`FORCE ROW LEVEL SECURITY`)

- **Status**: Accepted and Implemented
- **Context**: ClientVault serves multiple independent accounting firms (`firms`), each managing multiple client legal entities (`clients`). Isolation failure between firms is unacceptable.
- **Decision**: Use a single PostgreSQL 15 schema with `firm_id` on all tenant-scoped tables, enforcing `ENABLE ROW LEVEL SECURITY` and `FORCE ROW LEVEL SECURITY` across all 24 tenant/shared tables. Policies evaluate `NULLIF(current_setting('app.current_firm_id', true), '')::uuid` (fail-closed when unset).
- **Consequences**:
  - Denies all reads/writes by default when no tenant context is active.
  - Protects against table-owner bypass via `FORCE ROW LEVEL SECURITY` (when migrator is non-superuser).
  - Requires every application transaction to bind `app.current_firm_id` via `tenant_session()`.

## ADR-002: Composite Foreign Keys `(firm_id, <id>)` for Defense-in-Depth

- **Status**: Accepted and Implemented
- **Context**: Relying solely on RLS creates a single point of failure if a superuser connection or misconfigured session bypasses RLS.
- **Decision**: Define `UNIQUE (firm_id, id)` on tenant parent tables and reference them via composite `FOREIGN KEY (firm_id, <child_fk>)` across child tables.
- **Consequences**:
  - Cross-tenant relationships (e.g., linking Firm A's period to Firm B's client) fail with `IntegrityError` even when connected as PostgreSQL `postgres` superuser.
  - Slightly increases index footprint due to `(firm_id, id)` unique constraints.

## ADR-003: Transaction-Local GUC Binding and Pool Checkin Reset

- **Status**: Accepted and Implemented
- **Context**: Connection pooling (`SQLAlchemy` `QueuePool`) reuses DBAPI connections across requests and tenants. Session-level `SET` variables risk leaking tenant identity between pooled checkouts.
- **Decision**: `tenant_session()` sets `app.current_firm_id` using `set_config('app.current_firm_id', :firm_id, true)` (`is_local = true`) inside an explicit transaction block, and `create_db_engine()` attaches a `checkin` listener executing `RESET app.current_firm_id`.
- **Consequences**:
  - Tenant context clears automatically upon `COMMIT` or `ROLLBACK` and is explicitly scrubbed on connection checkin.
  - Requires all tenant work to execute inside an explicit transaction block (`tenant_session()`).

## ADR-004: Fixed-Point `NUMERIC(18, 4)` Precision and Reversal-Only Financial History

- **Status**: Accepted and Implemented
- **Context**: Floating-point types introduce rounding errors in accounting; overwriting or deleting posted financial records breaks auditability.
- **Decision**: Use `NUMERIC(18, 4)` for all monetary fields (and `NUMERIC(5, 2)` for `close_progress_pct`), enforce ISO-4217 3-letter uppercase regex checks on all currency fields, enforce single-sided debit/credit postings on `ledger_entries`, and attach `BEFORE UPDATE OR DELETE` triggers (`trg_transactions_immutable`, `trg_ledger_entries_immutable`).
- **Consequences**:
  - Exact decimal preservation (`Decimal`) from Python through `psycopg` to PostgreSQL.
  - Corrections to posted transactions or ledger entries must be recorded as new offsetting rows referencing `reverses_transaction_id` / `reverses_entry_id`.

## ADR-005: Database-Enforced Audit Immutability and Hash-Chain Metadata

- **Status**: Accepted and Implemented
- **Context**: Regulatory and external audit requirements demand tamper-evident, append-only audit trails.
- **Decision**: Protect `audit_events` with three independent layers: (1) revoke `UPDATE`/`DELETE` from `clientvault_app`, (2) RLS policies allowing `SELECT` and `INSERT` only, and (3) `trg_audit_events_immutable` blocking `UPDATE` and `DELETE` for all roles including superusers. Require 64-char SHA-256 hex formatting on `event_hash` and optional `prev_event_hash`.
- **Consequences**:
  - Historical audit rows cannot be modified or deleted in-place.
  - Phase 2 application services must populate `event_hash` and `prev_event_hash` consistently.

## ADR-006: Database-Enforced Separation of Duties and Advisory-Only AI Isolation

- **Status**: Accepted and Implemented
- **Context**: Accounting sign-offs and statutory deletion approvals require dual control; AI-assisted investigation summaries must never act as autonomous financial approvals or consume unisolated untrusted inputs.
- **Decision**:
  - `approval_decisions` and `deletion_records` enforce `decided_by_membership_id <> requested_by_membership_id` and `approved_by_membership_id <> requested_by_membership_id` via SQL `CHECK` constraints.
  - `investigation_records` enforces `untrusted_input_isolated = TRUE` and `is_ai_advisory = TRUE` via SQL `CHECK` constraints.
- **Consequences**:
  - Self-approval and non-advisory AI records are rejected by PostgreSQL regardless of application-layer bugs.

## ADR-007: Least-Privilege Role Separation (`clientvault_migrator` vs `clientvault_app`)

- **Status**: Accepted and Implemented
- **Context**: Runtime application code must never hold DDL ownership, `SUPERUSER`, or `BYPASSRLS` privileges.
- **Decision**: Separate `clientvault_migrator` (schema owner used solely for Alembic migrations, demoted to `NOSUPERUSER NOBYPASSRLS` after `pgcrypto` creation) from `clientvault_app` (`NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS`, granted `SELECT, INSERT, UPDATE` with explicit `REVOKE`s on sensitive tables).
- **Consequences**:
  - Application runtime cannot alter schema, disable triggers, or bypass RLS.
  - `pgcrypto` extension creation requires initial superuser bootstrap or pre-installation by a DBA prior to non-superuser Alembic runs.

## ADR-008: Externalized Secrets, Evidence Blobs, and KMS Key References

- **Status**: Accepted and Implemented
- **Context**: Storing secrets in configuration tables or raw evidence files inside the relational database harms security and backup scalability.
- **Decision**: `system_configurations` enforces `CHECK (is_secret = FALSE)`. `documents` stores cryptographic descriptors (`sha256_digest`, `encryption_key_id`, `encryption_algo`, `storage_backend`, `storage_key`) while binary payloads and encryption keys stay outside PostgreSQL. Connection strings are environment-driven (`backend/app/db/config.py`).
- **Consequences**:
  - Database dumps never contain raw evidence binaries or KMS key material.
  - Phase 2 storage services must write blobs atomically with SHA-256 verification matching `documents`.
