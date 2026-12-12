# Entity Relationship Diagram (ERD)

This document maps all **27 tables** implemented in `backend/alembic/versions/20261209_0001_phase1_initial_schema.py` and `backend/app/db/models/`.

## 1. Tenant, Identity, RBAC, and Client Core

```mermaid
erDiagram
    firms ||--o{ firm_memberships : "has members"
    firms ||--o{ roles : "defines custom roles"
    firms ||--o{ clients : "manages clients"
    users ||--o{ firm_memberships : "belongs to firms"
    users ||--o{ firm_memberships : "invited_by (SET NULL)"
    roles ||--o{ firm_memberships : "assigned role"
    roles ||--o{ role_permissions : "grants"
    permissions ||--o{ role_permissions : "mapped to"

    firms {
        uuid id PK
        varchar firm_code UK
        varchar legal_name
        varchar base_currency
        varchar timezone
        varchar status
        varchar deployment_mode
    }
    users {
        uuid id PK
        varchar email UK
        varchar full_name
        text password_hash
        varchar password_algo
        boolean mfa_enabled
        varchar status
    }
    roles {
        uuid id PK
        uuid firm_id FK "nullable for system roles"
        varchar code
        varchar name
        boolean is_system
    }
    permissions {
        uuid id PK
        varchar code UK
        varchar domain
    }
    role_permissions {
        uuid role_id PK,FK
        uuid permission_id PK,FK
    }
    firm_memberships {
        uuid id PK
        uuid firm_id FK
        uuid user_id FK
        uuid role_id FK
        varchar status
        uuid invited_by_user_id FK "nullable"
    }
    clients {
        uuid id PK
        uuid firm_id FK
        varchar client_code
        varchar legal_name
        varchar functional_currency
        varchar status
    }
```

## 2. Accounting Periods, Chart of Accounts, Transactions, and Ledger

All child relationships in this domain use composite foreign keys `(firm_id, <entity_id>)` referencing `(firm_id, id)` on the parent table.

```mermaid
erDiagram
    clients ||--o{ accounting_periods : "has periods"
    clients ||--o{ close_checklist_items : "scoped to"
    clients ||--o{ chart_of_accounts : "owns CoA"
    clients ||--o{ financial_accounts : "owns accounts"
    clients ||--o{ transactions : "owns transactions"
    clients ||--o{ ledger_entries : "owns ledger entries"

    accounting_periods ||--o{ close_checklist_items : "tracks close"
    accounting_periods ||--o{ transactions : "contains"
    accounting_periods ||--o{ ledger_entries : "contains"

    chart_of_accounts ||--o{ chart_of_accounts : "parent_account_id"
    chart_of_accounts ||--o{ financial_accounts : "maps to GL"
    chart_of_accounts ||--o{ ledger_entries : "posted to"

    financial_accounts ||--o{ transactions : "source account"
    transactions ||--o{ transactions : "reverses_transaction_id"
    transactions ||--o{ ledger_entries : "generates"
    ledger_entries ||--o{ ledger_entries : "reverses_entry_id"

    firm_memberships ||--o{ accounting_periods : "closed_by"
    firm_memberships ||--o{ close_checklist_items : "owner"
    firm_memberships ||--o{ ledger_entries : "approved_by"
```

## 3. Reconciliation, Exceptions, Investigation, Evidence, and Approvals

```mermaid
erDiagram
    reconciliation_runs ||--o{ reconciliation_matches : "produces"
    transactions ||--o{ reconciliation_matches : "source side"
    ledger_entries ||--o{ reconciliation_matches : "ledger side"

    reconciliation_matches ||--o{ exceptions : "flags"
    transactions ||--o{ exceptions : "references"
    financial_accounts ||--o{ exceptions : "references"
    accounting_periods ||--o{ exceptions : "scoped to"
    clients ||--o{ exceptions : "scoped to"

    exceptions ||--o{ investigation_records : "investigated in"
    exceptions ||--o{ assignments : "assigned via"
    exceptions ||--o{ approval_decisions : "approved via"
    ledger_entries ||--o{ approval_decisions : "approved via"

    retention_policies ||--o{ documents : "governs"
    documents ||--o{ evidence_links : "attached via"
    exceptions ||--o{ evidence_links : "evidenced by"
    reconciliation_matches ||--o{ evidence_links : "evidenced by"
    investigation_records ||--o{ evidence_links : "evidenced by"

    firm_memberships ||--o{ exceptions : "assignee"
    firm_memberships ||--o{ investigation_records : "investigated_by"
    firm_memberships ||--o{ documents : "uploaded_by"
    firm_memberships ||--o{ evidence_links : "linked_by"
    firm_memberships ||--o{ approval_decisions : "requested_by / decided_by"
    firm_memberships ||--o{ comments : "author"
    firm_memberships ||--o{ assignments : "assigned_to / assigned_by"
```

## 4. Governance, Audit, Jobs, Configuration, and Retention

```mermaid
erDiagram
    firms ||--o{ audit_events : "tenant audit trail"
    users ||--o{ audit_events : "actor_user_id"
    firm_memberships ||--o{ audit_events : "actor_membership_id"

    firms ||--o{ background_jobs : "async job metadata"
    firms ||--o{ system_configurations : "tenant settings"
    users ||--o{ system_configurations : "updated_by_user_id"

    firms ||--o{ retention_policies : "defines retention"
    retention_policies ||--o{ deletion_records : "governs deletion"
    firm_memberships ||--o{ deletion_records : "requested_by / approved_by"
```

## 5. Polymorphic & Logical Links

- `comments` uses a logical polymorphic reference `(target_type, target_id)` where `target_type IN ('exception', 'investigation', 'reconciliation', 'approval')` rather than a database foreign key on `target_id`. Tenant isolation is enforced by `(firm_id)` RLS and `(firm_id, author_membership_id) -> firm_memberships`.
- `deletion_records` uses `(subject_type, subject_id)` to reference the deletion target logically while enforcing tenant-scoped foreign keys to `retention_policies` and `firm_memberships`.
