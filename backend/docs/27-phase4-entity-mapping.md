# ClientVault Phase 4 — Domain Entity & Relationship Mapping

Phase 4 reuses the existing 27 Phase 1 tables (plus Phase 3 IAM tables) and adds only three targeted schema enhancements in Alembic migration `20261212_0004`.

## Domain-to-Schema Mapping

| Phase 4 Domain | Primary Phase 1 Tables Reused | Key Relationships & Composite Tenant FKs |
| :--- | :--- | :--- |
| **A. Client Management** | `clients` | Scoped by `firm_id -> firms.id`; parent target for `(firm_id, client_id)` across all operational tables |
| **B. Financial Periods** | `accounting_periods`, `system_configurations` | `(firm_id, client_id) -> clients(firm_id, id)`; optional `system_configurations.config_key = 'accounting.allow_overlapping_periods'` |
| **C. Accounts & Transactions** | `chart_of_accounts`, `financial_accounts`, `transactions`, `ledger_entries` | `financial_accounts` -> `(firm_id, client_id, gl_account_id)`; `transactions` -> `(firm_id, client_id, period_id, financial_account_id)`; `ledger_entries` links posted `transaction_id` & `gl_account_id` |
| **D. Documents & Evidence** | `documents`, `evidence_links` | `documents` -> `(firm_id, client_id, period_id)`; `evidence_links` -> `(firm_id, document_id)` + nullable targets (`transaction_id`, `exception_id`, `reconciliation_match_id`, `investigation_record_id`) |
| **E. Exceptions** | `exceptions`, `assignments`, `comments`, `audit_events` | `exceptions` -> `(firm_id, client_id, period_id)` + optional links; `assignments` & `comments` tie to `firm_memberships`; all transitions recorded in `audit_events` |
| **F. Reconciliations** | `reconciliation_runs`, `reconciliation_matches` | `reconciliation_runs` -> `(firm_id, client_id, period_id, financial_account_id)`; `reconciliation_matches` -> `(firm_id, reconciliation_run_id, source_transaction_id, ledger_entry_id)` |
| **Cross-Domain Idempotency** | `idempotency_records` *(new in 0004)* | `firm_id -> firms.id`, `UNIQUE (firm_id, operation, idempotency_key)` |

## Targeted Migration `20261212_0004` Additions

1. `documents.processing_status VARCHAR(32) NOT NULL DEFAULT 'registered'` with `CHECK (processing_status IN ('registered', 'validated', 'archived'))` (`ck_documents_processing_status_valid`).
2. `evidence_links.transaction_id UUID NULL` with tenant-composite FK `fk_evlink_tx` (`(firm_id, transaction_id) -> transactions(firm_id, id)`), index `ix_evlink_firm_tx`, and updated `ck_evidence_links_target_required` accepting any of `exception_id`, `reconciliation_match_id`, `investigation_record_id`, or `transaction_id`.
3. `idempotency_records` table storing canonical SHA-256 `request_hash`, serialized `response_payload` JSONB, `status_code`, and 24-hour `expires_at`, protected by `ENABLE` + `FORCE ROW LEVEL SECURITY` (`rls_idempotency_records_tenant_isolation`) and `SELECT, INSERT, UPDATE` grants to `clientvault_app`.
