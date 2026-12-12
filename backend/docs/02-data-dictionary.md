# Database Data Dictionary

This data dictionary documents all **27 PostgreSQL 15 tables**, columns, defaults, constraints, indexes, and triggers defined in `backend/app/db/models/` and `backend/alembic/versions/20261209_0001_phase1_initial_schema.py`.

## Shared Conventions

- **Primary Keys**: UUID v4 (`UUID`, `server_default=gen_random_uuid()` via `pgcrypto`), except `role_permissions` which uses composite `(role_id, permission_id)`.
- **Timestamps**: `TIMESTAMPTZ` (`DateTime(timezone=True)`), `server_default=timezone('UTC', now())`.
- **Naming Convention**: `pk_<table>`, `uq_<table>_<cols>`, `ck_<table>_<name>`, `fk_<short>`, `ix_<short>`.
- **Monetary Precision**: `NUMERIC(18, 4)` across all monetary columns; `NUMERIC(5, 2)` for `close_progress_pct`.

---

## Domain 1–3: Tenant, Identity, and RBAC (`backend/app/db/models/tenant.py`)

### 1. `firms`
Tenant root representing an accounting or bookkeeping firm. RLS: **ENABLED + FORCED** (`id = app.current_firm_id`).

| Column | Type | Nullable | Default | Constraints / Notes |
|---|---|---|---|---|
| `id` | `UUID` | NO | `gen_random_uuid()` | PK (`pk_firms`) |
| `firm_code` | `VARCHAR(64)` | NO | — | UNIQUE (`uq_firms_firm_code`) |
| `legal_name` | `VARCHAR(255)` | NO | — | — |
| `base_currency` | `VARCHAR(3)` | NO | — | CHECK `base_currency ~ '^[A-Z]{3}$'` |
| `timezone` | `VARCHAR(64)` | NO | `'UTC'` | — |
| `status` | `VARCHAR(32)` | NO | `'active'` | CHECK IN `('active', 'suspended', 'offboarding', 'archived')` |
| `deployment_mode` | `VARCHAR(32)` | NO | `'local_docker'` | CHECK IN `('local_docker', 'dedicated_vpc', 'managed_cloud')` |
| `created_at` | `TIMESTAMPTZ` | NO | `timezone('UTC', now())` | — |
| `updated_at` | `TIMESTAMPTZ` | NO | `timezone('UTC', now())` | — |

### 2. `users`
Global authenticated individual identity; tenant access is granted strictly via `firm_memberships`. RLS: **NOT ENABLED** (shared identity catalog).

| Column | Type | Nullable | Default | Constraints / Notes |
|---|---|---|---|---|
| `id` | `UUID` | NO | `gen_random_uuid()` | PK (`pk_users`) |
| `email` | `VARCHAR(320)` | NO | — | UNIQUE (`uq_users_email`), CHECK `position('@' in email) > 1` |
| `full_name` | `VARCHAR(255)` | NO | — | — |
| `password_hash` | `TEXT` | NO | — | Stored hash (e.g. Argon2id encoded string) |
| `password_algo` | `VARCHAR(32)` | NO | `'argon2id'` | CHECK IN `('argon2id', 'argon2id-v2')` |
| `mfa_enabled` | `BOOLEAN` | NO | `false` | — |
| `status` | `VARCHAR(32)` | NO | `'active'` | CHECK IN `('active', 'locked', 'disabled', 'pending_verification')` |
| `last_login_at` | `TIMESTAMPTZ` | YES | `NULL` | — |
| `created_at` | `TIMESTAMPTZ` | NO | `timezone('UTC', now())` | — |
| `updated_at` | `TIMESTAMPTZ` | NO | `timezone('UTC', now())` | — |

### 3. `roles`
System baseline (`firm_id IS NULL`) or tenant-scoped RBAC role. RLS: **ENABLED + FORCED** (read `firm_id IS NULL` or own firm; write own firm only).

| Column | Type | Nullable | Default | Constraints / Notes |
|---|---|---|---|---|
| `id` | `UUID` | NO | `gen_random_uuid()` | PK (`pk_roles`) |
| `firm_id` | `UUID` | YES | `NULL` | FK -> `firms.id` (`RESTRICT`) |
| `code` | `VARCHAR(64)` | NO | — | Partial unique `uq_roles_system_code` (`firm_id IS NULL`) & `uq_roles_firm_code` (`firm_id IS NOT NULL`) |
| `name` | `VARCHAR(128)` | NO | — | — |
| `description` | `TEXT` | YES | `NULL` | — |
| `is_system` | `BOOLEAN` | NO | `false` | — |
| `created_at` | `TIMESTAMPTZ` | NO | `timezone('UTC', now())` | — |

### 4. `permissions`
Atomic least-privilege capability token catalog. RLS: **NOT ENABLED**.

| Column | Type | Nullable | Default | Constraints / Notes |
|---|---|---|---|---|
| `id` | `UUID` | NO | `gen_random_uuid()` | PK (`pk_permissions`) |
| `code` | `VARCHAR(100)` | NO | — | UNIQUE (`uq_permissions_code`) |
| `domain` | `VARCHAR(64)` | NO | — | — |
| `description` | `TEXT` | NO | — | — |

### 5. `role_permissions`
Join table binding permissions to roles. RLS: **NOT ENABLED**.

| Column | Type | Nullable | Default | Constraints / Notes |
|---|---|---|---|---|
| `role_id` | `UUID` | NO | — | PK, FK -> `roles.id` (`CASCADE`) |
| `permission_id` | `UUID` | NO | — | PK, FK -> `permissions.id` (`CASCADE`) |

### 6. `firm_memberships`
Links a `user` to a `firm` with an explicit `role`. RLS: **ENABLED + FORCED**.

| Column | Type | Nullable | Default | Constraints / Notes |
|---|---|---|---|---|
| `id` | `UUID` | NO | `gen_random_uuid()` | PK (`pk_firm_memberships`), UQ `(firm_id, id)` |
| `firm_id` | `UUID` | NO | — | FK -> `firms.id` (`RESTRICT`), UQ `(firm_id, user_id)` |
| `user_id` | `UUID` | NO | — | FK -> `users.id` (`RESTRICT`) |
| `role_id` | `UUID` | NO | — | FK -> `roles.id` (`RESTRICT`) |
| `status` | `VARCHAR(32)` | NO | `'active'` | CHECK IN `('invited', 'active', 'suspended', 'revoked')` |
| `invited_by_user_id` | `UUID` | YES | `NULL` | FK -> `users.id` (`SET NULL`) |
| `joined_at` | `TIMESTAMPTZ` | YES | `NULL` | — |
| `created_at` | `TIMESTAMPTZ` | NO | `timezone('UTC', now())` | — |
| `updated_at` | `TIMESTAMPTZ` | NO | `timezone('UTC', now())` | — |

Index: `ix_firm_memberships_firm_status (firm_id, status)`.

---

## Domain 4–8: Clients, Close Cycle, Accounts, Transactions, and Ledger (`backend/app/db/models/accounting.py`)

### 7. `clients`
Legal entity managed by a tenant firm. RLS: **ENABLED + FORCED**.

| Column | Type | Nullable | Default | Constraints / Notes |
|---|---|---|---|---|
| `id` | `UUID` | NO | `gen_random_uuid()` | PK, UQ `(firm_id, id)` |
| `firm_id` | `UUID` | NO | — | FK -> `firms.id` (`RESTRICT`), UQ `(firm_id, client_code)` |
| `client_code` | `VARCHAR(64)` | NO | — | — |
| `legal_name` | `VARCHAR(255)` | NO | — | — |
| `sector` | `VARCHAR(120)` | YES | `NULL` | — |
| `registration_ref` | `VARCHAR(120)` | YES | `NULL` | — |
| `functional_currency` | `VARCHAR(3)` | NO | — | CHECK `functional_currency ~ '^[A-Z]{3}$'` |
| `status` | `VARCHAR(32)` | NO | `'active'` | CHECK IN `('active', 'onboarding', 'inactive', 'archived')` |
| `created_at` | `TIMESTAMPTZ` | NO | `timezone('UTC', now())` | — |
| `updated_at` | `TIMESTAMPTZ` | NO | `timezone('UTC', now())` | — |

Index: `ix_clients_firm_status (firm_id, status)`.

### 8. `accounting_periods`
Close cycle scoped to a firm and client. RLS: **ENABLED + FORCED**. Trigger: `trg_periods_transition` (`BEFORE UPDATE`).

| Column | Type | Nullable | Default | Constraints / Notes |
|---|---|---|---|---|
| `id` | `UUID` | NO | `gen_random_uuid()` | PK, UQ `(firm_id, id)` |
| `firm_id` | `UUID` | NO | — | UQ `(firm_id, client_id, period_code)` |
| `client_id` | `UUID` | NO | — | Composite FK `(firm_id, client_id) -> clients` (`RESTRICT`) |
| `period_code` | `VARCHAR(32)` | NO | — | — |
| `period_name` | `VARCHAR(64)` | NO | — | — |
| `start_date` | `DATE` | NO | — | — |
| `end_date` | `DATE` | NO | — | CHECK `end_date >= start_date` |
| `close_status` | `VARCHAR(32)` | NO | `'open'` | CHECK IN `('open', 'in_progress', 'in_review', 'closed', 'reopened')` |
| `close_progress_pct` | `NUMERIC(5, 2)` | NO | `0.00` | CHECK `0 <= close_progress_pct <= 100` |
| `closed_by_membership_id` | `UUID` | YES | `NULL` | Composite FK `(firm_id, closed_by_membership_id) -> firm_memberships` (`RESTRICT`) |
| `closed_at` | `TIMESTAMPTZ` | YES | `NULL` | — |
| `reopened_reason` | `TEXT` | YES | `NULL` | Required non-empty by trigger when `close_status = 'reopened'` |
| `version` | `INTEGER` | NO | `1` | Optimistic lock; auto-incremented by `trg_periods_transition` |
| `created_at` | `TIMESTAMPTZ` | NO | `timezone('UTC', now())` | — |
| `updated_at` | `TIMESTAMPTZ` | NO | `timezone('UTC', now())` | Refreshed by `trg_periods_transition` |

Index: `ix_periods_firm_client_status (firm_id, client_id, close_status)`.

### 9. `close_checklist_items`
Close readiness task and blocker tracker per period. RLS: **ENABLED + FORCED**.

| Column | Type | Nullable | Default | Constraints / Notes |
|---|---|---|---|---|
| `id` | `UUID` | NO | `gen_random_uuid()` | PK |
| `firm_id` | `UUID` | NO | — | — |
| `period_id` | `UUID` | NO | — | Composite FK `(firm_id, period_id) -> accounting_periods` (`RESTRICT`) |
| `client_id` | `UUID` | NO | — | Composite FK `(firm_id, client_id) -> clients` (`RESTRICT`) |
| `title` | `VARCHAR(255)` | NO | — | — |
| `category` | `VARCHAR(64)` | NO | — | — |
| `status` | `VARCHAR(32)` | NO | `'pending'` | CHECK IN `('pending', 'in_progress', 'blocked', 'completed', 'waived')` |
| `is_blocker` | `BOOLEAN` | NO | `false` | — |
| `owner_membership_id` | `UUID` | YES | `NULL` | Composite FK `(firm_id, owner_membership_id) -> firm_memberships` (`SET NULL`) |
| `due_at` | `TIMESTAMPTZ` | YES | `NULL` | — |
| `completed_at` | `TIMESTAMPTZ` | YES | `NULL` | — |
| `version` | `INTEGER` | NO | `1` | — |
| `created_at` | `TIMESTAMPTZ` | NO | `timezone('UTC', now())` | — |
| `updated_at` | `TIMESTAMPTZ` | NO | `timezone('UTC', now())` | — |

Index: `ix_checklist_firm_period (firm_id, period_id, status)`.

### 10. `chart_of_accounts`
Client-specific general ledger chart of accounts. RLS: **ENABLED + FORCED**.

| Column | Type | Nullable | Default | Constraints / Notes |
|---|---|---|---|---|
| `id` | `UUID` | NO | `gen_random_uuid()` | PK, UQ `(firm_id, id)` |
| `firm_id` | `UUID` | NO | — | UQ `(firm_id, client_id, account_code)` |
| `client_id` | `UUID` | NO | — | Composite FK `(firm_id, client_id) -> clients` (`RESTRICT`) |
| `account_code` | `VARCHAR(40)` | NO | — | — |
| `account_name` | `VARCHAR(255)` | NO | — | — |
| `account_type` | `VARCHAR(32)` | NO | — | CHECK IN `('asset', 'liability', 'equity', 'revenue', 'expense')` |
| `normal_balance` | `VARCHAR(16)` | NO | — | CHECK IN `('debit', 'credit')` |
| `currency` | `VARCHAR(3)` | NO | — | CHECK `currency ~ '^[A-Z]{3}$'` |
| `parent_account_id` | `UUID` | YES | `NULL` | Composite FK `(firm_id, parent_account_id) -> chart_of_accounts` (`RESTRICT`) |
| `is_active` | `BOOLEAN` | NO | `true` | — |
| `created_at` | `TIMESTAMPTZ` | NO | `timezone('UTC', now())` | — |
| `updated_at` | `TIMESTAMPTZ` | NO | `timezone('UTC', now())` | — |

Index: `ix_coa_firm_client (firm_id, client_id)`.

### 11. `financial_accounts`
External bank, payment gateway, or sub-ledger account mapped to a GL account. RLS: **ENABLED + FORCED**.

| Column | Type | Nullable | Default | Constraints / Notes |
|---|---|---|---|---|
| `id` | `UUID` | NO | `gen_random_uuid()` | PK, UQ `(firm_id, id)` |
| `firm_id` | `UUID` | NO | — | — |
| `client_id` | `UUID` | NO | — | Composite FK -> `clients` (`RESTRICT`) |
| `gl_account_id` | `UUID` | NO | — | Composite FK -> `chart_of_accounts` (`RESTRICT`) |
| `account_name` | `VARCHAR(255)` | NO | — | — |
| `account_kind` | `VARCHAR(32)` | NO | — | CHECK IN `('bank', 'credit_card', 'payment_gateway', 'ap_subledger', 'ar_subledger', 'payroll', 'clearing')` |
| `institution_name` | `VARCHAR(160)` | YES | `NULL` | — |
| `account_mask` | `VARCHAR(32)` | YES | `NULL` | — |
| `currency` | `VARCHAR(3)` | NO | — | CHECK `currency ~ '^[A-Z]{3}$'` |
| `status` | `VARCHAR(32)` | NO | `'active'` | CHECK IN `('active', 'inactive', 'closed')` |
| `last_reconciled_at` | `TIMESTAMPTZ` | YES | `NULL` | — |
| `created_at` | `TIMESTAMPTZ` | NO | `timezone('UTC', now())` | — |
| `updated_at` | `TIMESTAMPTZ` | NO | `timezone('UTC', now())` | — |

Index: `ix_fin_acc_firm_client (firm_id, client_id)`.

### 12. `transactions`
Source/imported financial transaction record. RLS: **ENABLED + FORCED**. Trigger: `trg_transactions_immutable` (`BEFORE UPDATE OR DELETE`).

| Column | Type | Nullable | Default | Constraints / Notes |
|---|---|---|---|---|
| `id` | `UUID` | NO | `gen_random_uuid()` | PK, UQ `(firm_id, id)` |
| `firm_id` | `UUID` | NO | — | UQ `(firm_id, idempotency_key)`, UQ `(firm_id, financial_account_id, external_transaction_ref)` |
| `client_id` | `UUID` | NO | — | Composite FK -> `clients` (`RESTRICT`) |
| `period_id` | `UUID` | NO | — | Composite FK -> `accounting_periods` (`RESTRICT`) |
| `financial_account_id` | `UUID` | NO | — | Composite FK -> `financial_accounts` (`RESTRICT`) |
| `source_system` | `VARCHAR(64)` | NO | — | CHECK IN `('bank_statement', 'general_ledger', 'ap_invoice', 'settlement_report', 'payroll', 'manual_upload')` |
| `external_transaction_ref` | `VARCHAR(160)` | NO | — | Immutable once `posted`/`reconciled`/`reversed` |
| `idempotency_key` | `VARCHAR(160)` | NO | — | — |
| `transaction_date` | `DATE` | NO | — | Immutable once `posted`/`reconciled`/`reversed` |
| `posted_at` | `TIMESTAMPTZ` | YES | `NULL` | — |
| `direction` | `VARCHAR(16)` | NO | — | CHECK IN `('debit', 'credit')`; immutable once posted |
| `amount` | `NUMERIC(18, 4)` | NO | — | CHECK `amount > 0`; immutable once posted |
| `currency` | `VARCHAR(3)` | NO | — | CHECK `currency ~ '^[A-Z]{3}$'`; immutable once posted |
| `description` | `TEXT` | NO | — | — |
| `counterparty_name` | `VARCHAR(255)` | YES | `NULL` | — |
| `status` | `VARCHAR(32)` | NO | `'imported'` | CHECK IN `('imported', 'posted', 'reconciled', 'reversed', 'voided')` |
| `reverses_transaction_id` | `UUID` | YES | `NULL` | Composite FK -> `transactions` (`RESTRICT`) |
| `raw_payload_hash` | `VARCHAR(64)` | NO | — | CHECK `raw_payload_hash ~ '^[0-9a-f]{64}$'`; immutable once posted |
| `created_at` | `TIMESTAMPTZ` | NO | `timezone('UTC', now())` | Append-only (`CreatedAtMixin`) |

Index: `ix_tx_firm_period_account (firm_id, period_id, financial_account_id, transaction_date)`.

### 13. `ledger_entries`
General ledger posting line with single-sided debit/credit constraint and reversal link. RLS: **ENABLED + FORCED**. Trigger: `trg_ledger_entries_immutable` (`BEFORE UPDATE OR DELETE`).

| Column | Type | Nullable | Default | Constraints / Notes |
|---|---|---|---|---|
| `id` | `UUID` | NO | `gen_random_uuid()` | PK, UQ `(firm_id, id)` |
| `firm_id` | `UUID` | NO | — | — |
| `client_id` | `UUID` | NO | — | Composite FK -> `clients` (`RESTRICT`) |
| `period_id` | `UUID` | NO | — | Composite FK -> `accounting_periods` (`RESTRICT`) |
| `gl_account_id` | `UUID` | NO | — | Composite FK -> `chart_of_accounts` (`RESTRICT`) |
| `transaction_id` | `UUID` | YES | `NULL` | Composite FK -> `transactions` (`RESTRICT`) |
| `journal_batch_ref` | `VARCHAR(120)` | NO | — | — |
| `entry_date` | `DATE` | NO | — | Immutable once `posted`/`reversed` |
| `debit_amount` | `NUMERIC(18, 4)` | NO | `0.0000` | CHECK `>= 0` & single-sided posting |
| `credit_amount` | `NUMERIC(18, 4)` | NO | `0.0000` | CHECK `>= 0` & single-sided posting |
| `currency` | `VARCHAR(3)` | NO | — | CHECK `currency ~ '^[A-Z]{3}$'` |
| `status` | `VARCHAR(32)` | NO | `'draft'` | CHECK IN `('draft', 'posted', 'reversed')` |
| `reverses_entry_id` | `UUID` | YES | `NULL` | Composite FK -> `ledger_entries` (`RESTRICT`) |
| `approved_by_membership_id` | `UUID` | YES | `NULL` | Composite FK -> `firm_memberships` (`RESTRICT`) |
| `created_at` | `TIMESTAMPTZ` | NO | `timezone('UTC', now())` | — |

Index: `ix_le_firm_period_gl (firm_id, period_id, gl_account_id, entry_date)`.

---

## Domain 9–14: Reconciliation, Exceptions, Investigation, Evidence, Approvals, Collaboration (`backend/app/db/models/operations.py`)

### 14. `reconciliation_runs`
Reconciliation execution header. RLS: **ENABLED + FORCED**.

| Column | Type | Nullable | Default | Constraints / Notes |
|---|---|---|---|---|
| `id` | `UUID` | NO | `gen_random_uuid()` | PK, UQ `(firm_id, id)` |
| `firm_id` | `UUID` | NO | — | UQ `(firm_id, idempotency_key)` |
| `client_id` | `UUID` | NO | — | Composite FK -> `clients` (`RESTRICT`) |
| `period_id` | `UUID` | NO | — | Composite FK -> `accounting_periods` (`RESTRICT`) |
| `financial_account_id` | `UUID` | NO | — | Composite FK -> `financial_accounts` (`RESTRICT`) |
| `idempotency_key` | `VARCHAR(160)` | NO | — | — |
| `run_status` | `VARCHAR(32)` | NO | `'queued'` | CHECK IN `('queued', 'running', 'completed', 'failed')` |
| `initiated_by_membership_id` | `UUID` | YES | `NULL` | Composite FK -> `firm_memberships` (`SET NULL`) |
| `total_source_amount` | `NUMERIC(18, 4)` | NO | `0.0000` | — |
| `total_ledger_amount` | `NUMERIC(18, 4)` | NO | `0.0000` | — |
| `net_variance_amount` | `NUMERIC(18, 4)` | NO | `0.0000` | — |
| `currency` | `VARCHAR(3)` | NO | — | CHECK `currency ~ '^[A-Z]{3}$'` |
| `started_at` | `TIMESTAMPTZ` | YES | `NULL` | — |
| `completed_at` | `TIMESTAMPTZ` | YES | `NULL` | — |
| `version` | `INTEGER` | NO | `1` | — |
| `created_at` / `updated_at` | `TIMESTAMPTZ` | NO | `timezone('UTC', now())` | — |

Index: `ix_recon_runs_firm_period_acc (firm_id, period_id, financial_account_id)`.

### 15. `reconciliation_matches`
Derived matching result linking transactions and/or ledger entries. RLS: **ENABLED + FORCED**.

| Column | Type | Nullable | Default | Constraints / Notes |
|---|---|---|---|---|
| `id` | `UUID` | NO | `gen_random_uuid()` | PK, UQ `(firm_id, id)` |
| `firm_id` | `UUID` | NO | — | — |
| `reconciliation_run_id` | `UUID` | NO | — | Composite FK -> `reconciliation_runs` (`RESTRICT`) |
| `client_id` | `UUID` | NO | — | Composite FK -> `clients` (`RESTRICT`) |
| `period_id` | `UUID` | NO | — | Composite FK -> `accounting_periods` (`RESTRICT`) |
| `source_transaction_id` | `UUID` | YES | `NULL` | Composite FK -> `transactions` (`RESTRICT`); CHECK at least one of tx/le NOT NULL |
| `ledger_entry_id` | `UUID` | YES | `NULL` | Composite FK -> `ledger_entries` (`RESTRICT`) |
| `match_status` | `VARCHAR(32)` | NO | — | CHECK IN `('matched', 'unmatched', 'partially_matched')` |
| `matched_amount` | `NUMERIC(18, 4)` | NO | `0.0000` | CHECK `matched_amount >= 0` |
| `variance_amount` | `NUMERIC(18, 4)` | NO | `0.0000` | — |
| `currency` | `VARCHAR(3)` | NO | — | CHECK `currency ~ '^[A-Z]{3}$'` |
| `matching_rationale` | `TEXT` | NO | — | — |
| `created_at` | `TIMESTAMPTZ` | NO | `timezone('UTC', now())` | — |

Index: `ix_recon_matches_firm_run_status (firm_id, reconciliation_run_id, match_status)`.

### 16. `exceptions`
Prioritised accounting discrepancy requiring investigation and sign-off. RLS: **ENABLED + FORCED**. Trigger: `trg_exceptions_transition` (`BEFORE UPDATE`).

| Column | Type | Nullable | Default | Constraints / Notes |
|---|---|---|---|---|
| `id` | `UUID` | NO | `gen_random_uuid()` | PK, UQ `(firm_id, id)` |
| `firm_id` | `UUID` | NO | — | UQ `(firm_id, exception_ref)` |
| `client_id` | `UUID` | NO | — | Composite FK -> `clients` (`RESTRICT`) |
| `period_id` | `UUID` | NO | — | Composite FK -> `accounting_periods` (`RESTRICT`) |
| `financial_account_id` | `UUID` | YES | `NULL` | Composite FK -> `financial_accounts` (`RESTRICT`) |
| `reconciliation_match_id` | `UUID` | YES | `NULL` | Composite FK -> `reconciliation_matches` (`RESTRICT`) |
| `transaction_id` | `UUID` | YES | `NULL` | Composite FK -> `transactions` (`RESTRICT`) |
| `exception_ref` | `VARCHAR(40)` | NO | — | — |
| `title` | `VARCHAR(255)` | NO | — | — |
| `flagged_reason` | `TEXT` | NO | — | — |
| `required_action` | `TEXT` | NO | — | — |
| `classification` | `VARCHAR(32)` | NO | `'system_anomaly'` | CHECK IN `('system_anomaly', 'confirmed_error', 'false_positive')` |
| `severity` | `VARCHAR(16)` | NO | — | CHECK IN `('low', 'medium', 'high', 'critical')` |
| `materiality` | `VARCHAR(16)` | NO | `'standard'` | CHECK IN `('standard', 'material')` |
| `impact_amount` | `NUMERIC(18, 4)` | NO | — | CHECK `impact_amount >= 0` |
| `currency` | `VARCHAR(3)` | NO | — | CHECK `currency ~ '^[A-Z]{3}$'` |
| `status` | `VARCHAR(32)` | NO | `'open'` | CHECK IN `('open', 'evidence_requested', 'reviewed', 'approved', 'escalated', 'resolved', 'dismissed')` |
| `assignee_membership_id` | `UUID` | YES | `NULL` | Composite FK -> `firm_memberships` (`SET NULL`) |
| `ageing_started_at` | `TIMESTAMPTZ` | NO | `timezone('UTC', now())` | — |
| `version` | `INTEGER` | NO | `1` | Auto-incremented by `trg_exceptions_transition` |
| `created_at` / `updated_at` | `TIMESTAMPTZ` | NO | `timezone('UTC', now())` | `updated_at` refreshed by trigger |

Indexes: `ix_exceptions_firm_status_sev (firm_id, status, severity, ageing_started_at)`, `ix_exceptions_firm_client_period (firm_id, client_id, period_id)`.

### 17. `investigation_records`
Advisory AI-assisted analysis and human findings for an exception. RLS: **ENABLED + FORCED**.

| Column | Type | Nullable | Default | Constraints / Notes |
|---|---|---|---|---|
| `id` | `UUID` | NO | `gen_random_uuid()` | PK, UQ `(firm_id, id)` |
| `firm_id` | `UUID` | NO | — | — |
| `exception_id` | `UUID` | NO | — | Composite FK -> `exceptions` (`RESTRICT`) |
| `source_provenance` | `VARCHAR(64)` | NO | — | — |
| `untrusted_input_isolated` | `BOOLEAN` | NO | `true` | CHECK `untrusted_input_isolated = TRUE` |
| `is_ai_advisory` | `BOOLEAN` | NO | `true` | CHECK `is_ai_advisory = TRUE` |
| `ai_summary` | `TEXT` | YES | `NULL` | — |
| `ai_rationale` | `TEXT` | YES | `NULL` | — |
| `ai_confidence` | `VARCHAR(16)` | YES | `NULL` | CHECK IN `('low', 'medium', 'high')` or `NULL` |
| `ai_confidence_basis` | `TEXT` | YES | `NULL` | — |
| `human_findings` | `TEXT` | YES | `NULL` | — |
| `investigated_by_membership_id` | `UUID` | YES | `NULL` | Composite FK -> `firm_memberships` (`SET NULL`) |
| `investigated_at` | `TIMESTAMPTZ` | YES | `NULL` | — |
| `created_at` / `updated_at` | `TIMESTAMPTZ` | NO | `timezone('UTC', now())` | — |

Index: `ix_inv_firm_exception (firm_id, exception_id)`.

### 18. `documents`
Metadata and cryptographic integrity descriptors for stored evidence files. RLS: **ENABLED + FORCED**. Trigger: `trg_documents_legal_hold` (`BEFORE UPDATE OR DELETE`).

| Column | Type | Nullable | Default | Constraints / Notes |
|---|---|---|---|---|
| `id` | `UUID` | NO | `gen_random_uuid()` | PK, UQ `(firm_id, id)` |
| `firm_id` | `UUID` | NO | — | UQ `(firm_id, storage_key)` |
| `client_id` | `UUID` | NO | — | Composite FK -> `clients` (`RESTRICT`) |
| `period_id` | `UUID` | YES | `NULL` | Composite FK -> `accounting_periods` (`RESTRICT`) |
| `storage_backend` | `VARCHAR(32)` | NO | `'configurable_fs'` | CHECK IN `('configurable_fs', 's3_compatible', 'azure_blob', 'gcs')` |
| `storage_key` | `VARCHAR(512)` | NO | — | — |
| `original_filename` | `VARCHAR(255)` | NO | — | — |
| `mime_type` | `VARCHAR(128)` | NO | — | — |
| `byte_size` | `BIGINT` | NO | — | CHECK `byte_size > 0` |
| `sha256_digest` | `VARCHAR(64)` | NO | — | CHECK `sha256_digest ~ '^[0-9a-f]{64}$'` |
| `encryption_key_id` | `VARCHAR(128)` | NO | — | KMS/key reference (key material stays external) |
| `encryption_algo` | `VARCHAR(64)` | NO | `'AES-256-GCM'` | — |
| `uploaded_by_membership_id` | `UUID` | NO | — | Composite FK -> `firm_memberships` (`RESTRICT`) |
| `retention_policy_id` | `UUID` | YES | `NULL` | Composite FK -> `retention_policies` (`RESTRICT`) |
| `legal_hold` | `BOOLEAN` | NO | `false` | Protected by `trg_documents_legal_hold` |
| `deleted_at` | `TIMESTAMPTZ` | YES | `NULL` | Cannot be set while `legal_hold = true` |
| `created_at` | `TIMESTAMPTZ` | NO | `timezone('UTC', now())` | — |

Index: `ix_documents_firm_client (firm_id, client_id, period_id)`.

### 19. `evidence_links`
Associates verified documents with exceptions, matches, or investigations. RLS: **ENABLED + FORCED**.

| Column | Type | Nullable | Default | Constraints / Notes |
|---|---|---|---|---|
| `id` | `UUID` | NO | `gen_random_uuid()` | PK |
| `firm_id` | `UUID` | NO | — | — |
| `document_id` | `UUID` | NO | — | Composite FK -> `documents` (`RESTRICT`) |
| `exception_id` | `UUID` | YES | `NULL` | Composite FK -> `exceptions` (`RESTRICT`) |
| `reconciliation_match_id` | `UUID` | YES | `NULL` | Composite FK -> `reconciliation_matches` (`RESTRICT`) |
| `investigation_record_id` | `UUID` | YES | `NULL` | Composite FK -> `investigation_records` (`RESTRICT`) |
| `linked_by_membership_id` | `UUID` | NO | — | Composite FK -> `firm_memberships` (`RESTRICT`) |
| `notes` | `TEXT` | YES | `NULL` | CHECK at least one target FK is NOT NULL |
| `created_at` | `TIMESTAMPTZ` | NO | `timezone('UTC', now())` | — |

Index: `ix_evlink_firm_doc (firm_id, document_id)`.

### 20. `approval_decisions`
Explicit human review and sign-off record with DB-enforced separation of duties. RLS: **ENABLED + FORCED**.

| Column | Type | Nullable | Default | Constraints / Notes |
|---|---|---|---|---|
| `id` | `UUID` | NO | `gen_random_uuid()` | PK |
| `firm_id` | `UUID` | NO | — | — |
| `client_id` | `UUID` | NO | — | Composite FK -> `clients` (`RESTRICT`) |
| `period_id` | `UUID` | NO | — | Composite FK -> `accounting_periods` (`RESTRICT`) |
| `target_type` | `VARCHAR(32)` | NO | — | CHECK IN `('exception_resolution', 'ledger_adjustment', 'period_close')` |
| `exception_id` | `UUID` | YES | `NULL` | Composite FK -> `exceptions` (`RESTRICT`) |
| `ledger_entry_id` | `UUID` | YES | `NULL` | Composite FK -> `ledger_entries` (`RESTRICT`) |
| `requested_by_membership_id` | `UUID` | NO | — | Composite FK -> `firm_memberships` (`RESTRICT`) |
| `decided_by_membership_id` | `UUID` | YES | `NULL` | Composite FK -> `firm_memberships` (`RESTRICT`); CHECK `<> requested_by_membership_id` |
| `decision_status` | `VARCHAR(32)` | NO | `'pending'` | CHECK IN `('pending', 'approved', 'rejected', 'escalated')` |
| `decision_rationale` | `TEXT` | YES | `NULL` | Required non-empty when `decision_status <> 'pending'` |
| `decided_at` | `TIMESTAMPTZ` | YES | `NULL` | — |
| `version` | `INTEGER` | NO | `1` | — |
| `created_at` / `updated_at` | `TIMESTAMPTZ` | NO | `timezone('UTC', now())` | — |

Index: `ix_appr_firm_status (firm_id, decision_status, period_id)`.

### 21. `comments`
Reviewer notes and follow-up dialogue. RLS: **ENABLED + FORCED**.

| Column | Type | Nullable | Default | Constraints / Notes |
|---|---|---|---|---|
| `id` | `UUID` | NO | `gen_random_uuid()` | PK |
| `firm_id` | `UUID` | NO | — | — |
| `target_type` | `VARCHAR(32)` | NO | — | CHECK IN `('exception', 'investigation', 'reconciliation', 'approval')` |
| `target_id` | `UUID` | NO | — | Logical target UUID |
| `author_membership_id` | `UUID` | NO | — | Composite FK -> `firm_memberships` (`RESTRICT`) |
| `body` | `TEXT` | NO | — | CHECK `length(trim(body)) > 0` |
| `created_at` / `updated_at` | `TIMESTAMPTZ` | NO | `timezone('UTC', now())` | — |

Index: `ix_comments_firm_target (firm_id, target_type, target_id)`.

### 22. `assignments`
Ownership assignment history for exceptions. RLS: **ENABLED + FORCED**.

| Column | Type | Nullable | Default | Constraints / Notes |
|---|---|---|---|---|
| `id` | `UUID` | NO | `gen_random_uuid()` | PK |
| `firm_id` | `UUID` | NO | — | — |
| `exception_id` | `UUID` | NO | — | Composite FK -> `exceptions` (`RESTRICT`) |
| `assigned_to_membership_id` | `UUID` | YES | `NULL` | Composite FK -> `firm_memberships` (`SET NULL`) |
| `assigned_by_membership_id` | `UUID` | NO | — | Composite FK -> `firm_memberships` (`RESTRICT`) |
| `reason` | `TEXT` | YES | `NULL` | — |
| `assigned_at` | `TIMESTAMPTZ` | NO | `timezone('UTC', now())` | — |

Index: `ix_assignments_firm_exc (firm_id, exception_id, assigned_at)`.

---

## Domain 15–18: Audit, Background Jobs, Configuration, Retention & Deletion (`backend/app/db/models/governance.py`)

### 23. `audit_events`
Append-only, hash-chained audit trail record. RLS: **ENABLED + FORCED** (`SELECT` and `INSERT` policies only). Trigger: `trg_audit_events_immutable` (`BEFORE UPDATE OR DELETE`).

| Column | Type | Nullable | Default | Constraints / Notes |
|---|---|---|---|---|
| `id` | `UUID` | NO | `gen_random_uuid()` | PK |
| `firm_id` | `UUID` | NO | — | FK -> `firms.id` (`RESTRICT`) |
| `actor_user_id` | `UUID` | YES | `NULL` | FK -> `users.id` (`RESTRICT`) |
| `actor_membership_id` | `UUID` | YES | `NULL` | Composite FK -> `firm_memberships` (`RESTRICT`) |
| `actor_role` | `VARCHAR(64)` | NO | — | — |
| `action` | `VARCHAR(80)` | NO | — | — |
| `entity_type` | `VARCHAR(64)` | NO | — | — |
| `entity_id` | `UUID` | NO | — | — |
| `previous_state_ref` | `JSONB` | YES | `NULL` | — |
| `new_state_ref` | `JSONB` | YES | `NULL` | — |
| `evidence_refs` | `JSONB` | NO | `'[]'::jsonb` | — |
| `correlation_id` | `UUID` | NO | — | — |
| `request_id` | `VARCHAR(128)` | YES | `NULL` | — |
| `prev_event_hash` | `VARCHAR(64)` | YES | `NULL` | CHECK `IS NULL OR ~ '^[0-9a-f]{64}$'` |
| `event_hash` | `VARCHAR(64)` | NO | — | CHECK `~ '^[0-9a-f]{64}$'` |
| `occurred_at` | `TIMESTAMPTZ` | NO | `timezone('UTC', now())` | — |

Indexes: `ix_audit_firm_occurred (firm_id, occurred_at)`, `ix_audit_firm_entity (firm_id, entity_type, entity_id)`.

### 24. `background_jobs`
Idempotent background job metadata. RLS: **ENABLED + FORCED**.

| Column | Type | Nullable | Default | Constraints / Notes |
|---|---|---|---|---|
| `id` | `UUID` | NO | `gen_random_uuid()` | PK |
| `firm_id` | `UUID` | NO | — | FK -> `firms.id` (`RESTRICT`), UQ `(firm_id, idempotency_key)` |
| `job_type` | `VARCHAR(64)` | NO | — | — |
| `idempotency_key` | `VARCHAR(160)` | NO | — | — |
| `status` | `VARCHAR(32)` | NO | `'queued'` | CHECK IN `('queued', 'running', 'succeeded', 'failed', 'dead_letter')` |
| `payload_metadata` | `JSONB` | NO | `'{}'::jsonb` | — |
| `attempt_count` | `INTEGER` | NO | `0` | CHECK `attempt_count >= 0` |
| `max_attempts` | `INTEGER` | NO | `3` | CHECK `max_attempts >= 1` |
| `locked_by` | `VARCHAR(128)` | YES | `NULL` | — |
| `locked_at` | `TIMESTAMPTZ` | YES | `NULL` | — |
| `started_at` | `TIMESTAMPTZ` | YES | `NULL` | — |
| `finished_at` | `TIMESTAMPTZ` | YES | `NULL` | — |
| `error_summary` | `TEXT` | YES | `NULL` | — |
| `created_at` / `updated_at` | `TIMESTAMPTZ` | NO | `timezone('UTC', now())` | — |

Index: `ix_jobs_firm_status (firm_id, status, created_at)`.

### 25. `system_configurations`
Non-secret global (`firm_id IS NULL`) and tenant-level operational configuration settings. RLS: **ENABLED + FORCED** (shared-or-tenant policy).

| Column | Type | Nullable | Default | Constraints / Notes |
|---|---|---|---|---|
| `id` | `UUID` | NO | `gen_random_uuid()` | PK |
| `firm_id` | `UUID` | YES | `NULL` | FK -> `firms.id` (`RESTRICT`) |
| `config_key` | `VARCHAR(128)` | NO | — | Partial UQ `uq_sysconfig_global_key` & `uq_sysconfig_firm_key` |
| `config_value` | `JSONB` | NO | — | — |
| `is_secret` | `BOOLEAN` | NO | `false` | CHECK `is_secret = FALSE` (blocks storing secrets in DB config table) |
| `updated_by_user_id` | `UUID` | YES | `NULL` | FK -> `users.id` (`SET NULL`) |
| `created_at` / `updated_at` | `TIMESTAMPTZ` | NO | `timezone('UTC', now())` | — |

### 26. `retention_policies`
Statutory and compliance retention rules per tenant. RLS: **ENABLED + FORCED**.

| Column | Type | Nullable | Default | Constraints / Notes |
|---|---|---|---|---|
| `id` | `UUID` | NO | `gen_random_uuid()` | PK, UQ `(firm_id, id)` |
| `firm_id` | `UUID` | NO | — | FK -> `firms.id` (`RESTRICT`), UQ `(firm_id, record_category)` |
| `record_category` | `VARCHAR(64)` | NO | — | CHECK IN `('financial_ledger', 'reconciliation', 'exception_investigation', 'document_evidence', 'audit_log', 'pii_account')` |
| `retention_days` | `INTEGER` | NO | — | CHECK `retention_days >= 365 OR record_category = 'pii_account'` |
| `legal_framework` | `VARCHAR(64)` | NO | — | CHECK IN `('DPDP', 'GDPR', 'STATUTORY_TAX', 'FIRM_POLICY')` |
| `auto_archive` | `BOOLEAN` | NO | `true` | — |
| `is_active` | `BOOLEAN` | NO | `true` | — |
| `created_at` / `updated_at` | `TIMESTAMPTZ` | NO | `timezone('UTC', now())` | — |

### 27. `deletion_records`
Audited deletion and legal-hold evaluation workflow. RLS: **ENABLED + FORCED**.

| Column | Type | Nullable | Default | Constraints / Notes |
|---|---|---|---|---|
| `id` | `UUID` | NO | `gen_random_uuid()` | PK |
| `firm_id` | `UUID` | NO | — | — |
| `retention_policy_id` | `UUID` | NO | — | Composite FK -> `retention_policies` (`RESTRICT`) |
| `subject_type` | `VARCHAR(64)` | NO | — | — |
| `subject_id` | `UUID` | NO | — | — |
| `legal_basis` | `VARCHAR(64)` | NO | — | — |
| `status` | `VARCHAR(32)` | NO | `'requested'` | CHECK IN `('requested', 'approved', 'blocked_legal_hold', 'executed', 'rejected')` |
| `requested_by_membership_id` | `UUID` | NO | — | Composite FK -> `firm_memberships` (`RESTRICT`) |
| `approved_by_membership_id` | `UUID` | YES | `NULL` | Composite FK -> `firm_memberships` (`RESTRICT`); CHECK `<> requested_by_membership_id` |
| `scheduled_for` | `TIMESTAMPTZ` | YES | `NULL` | — |
| `executed_at` | `TIMESTAMPTZ` | YES | `NULL` | — |
| `notes` | `TEXT` | YES | `NULL` | — |
| `created_at` / `updated_at` | `TIMESTAMPTZ` | NO | `timezone('UTC', now())` | — |

Index: `ix_deletion_firm_status (firm_id, status)`.
