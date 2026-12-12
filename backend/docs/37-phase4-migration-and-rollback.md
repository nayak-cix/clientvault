# ClientVault Phase 4 — Migration & Rollback Guide

## Migration `20261212_0004` (`20261212_0004_phase4_domain_support.py`)

- **Revises**: `20261212_0003` (Phase 3 IAM schema)
- **Upgrade Changes**:
  1. `documents`: Adds `processing_status VARCHAR(32) NOT NULL DEFAULT 'registered'` + check constraint `ck_documents_processing_status_valid` (`'registered' | 'validated' | 'archived'`). Backward-compatible default safely backfills existing rows.
  2. `evidence_links`: Adds nullable `transaction_id UUID`, composite foreign key `fk_evlink_tx` (`(firm_id, transaction_id) -> transactions(firm_id, id)` `ON DELETE RESTRICT`), index `ix_evlink_firm_tx`, and extends `ck_evidence_links_target_required` to accept `transaction_id`.
  3. `idempotency_records`: Creates table with `uq_idempotency_records_firm_operation_key`, SHA-256 check constraint, status-code check constraint, `ix_idempotency_firm_expires`, `ENABLE` + `FORCE ROW LEVEL SECURITY` (`rls_idempotency_records_tenant_isolation`), and `SELECT, INSERT, UPDATE` grants to `clientvault_app`.

## Deterministic Downgrade Ordering (`20261212_0004 -> 20261212_0003`)

1. Drop RLS policy `rls_idempotency_records_tenant_isolation` and drop `idempotency_records`.
2. Drop index `ix_evlink_firm_tx`, restore original 3-column `ck_evidence_links_target_required` check constraint, drop `fk_evlink_tx` and `evidence_links.transaction_id`.
3. Drop `ck_documents_processing_status_valid` and `documents.processing_status`.

**Data Recovery Note**: Downgrading drops `idempotency_records` (24-hour API idempotency replay cache), `evidence_links.transaction_id` links, and `documents.processing_status`. Capture a `pg_dump` backup prior to downgrading production instances; if `evidence_links` rows exist referencing only `transaction_id`, restoring the 3-column check constraint requires clearing or migrating those rows first.
