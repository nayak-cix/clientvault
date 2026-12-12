# Database Security Checklist (Phase 1)

## 1. Implemented & Verified Controls

| Control Area | Requirement / Check | Implementation Reference | Status |
|---|---|---|---|
| **No Hardcoded Secrets** | DB URLs and passwords loaded exclusively from environment; `RuntimeError` if missing. | `backend/app/db/config.py`, `backend/.env.example` | **Verified** |
| **No Secrets in DB Config Table** | `system_configurations.is_secret` constrained to `FALSE`. | `SystemConfiguration` (`ck_system_configurations_no_secrets_in_config_table`) | **Verified** |
| **Least-Privilege Runtime Role** | `clientvault_app` uses `NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS`; no `DELETE` privileges. | `backend/alembic/versions/20261209_0001_phase1_initial_schema.py`, `backend/tests/conftest.py` | **Verified** |
| **RLS + FORCE RLS** | Enabled and forced on all 24 tenant/shared tables; fail-closed when `app.current_firm_id` is unset. | Migration lines 868–944; `test_all_domain_tables_and_rls_enabled`, `test_rls_denies_reads_and_writes_without_tenant_context` | **Verified** |
| **Pool Hygiene** | Transaction-local `set_config(..., true)` + SQLAlchemy `checkin` `RESET app.current_firm_id`. | `backend/app/db/session.py`; `test_pooled_connection_does_not_leak_tenant_context` | **Verified** |
| **Composite Tenant FKs** | `(firm_id, <fk>)` prevents cross-tenant references even under RLS bypass. | ORM + Migration FKs; `test_composite_fk_blocks_cross_tenant_relationship_even_with_rls_disabled` | **Verified** |
| **Audit Immutability** | Revoked `UPDATE`/`DELETE`, RLS `SELECT`/`INSERT` only, and `trg_audit_events_immutable` blocking superusers. | Migration lines 722–735, 892–904, 954; `test_audit_event_immutable_for_app_and_migrator` | **Verified** |
| **Financial Precision & Immutability** | `NUMERIC(18, 4)`, ISO-4217 checks, single-sided ledger check, reversal-only triggers on posted records. | `accounting.py`, migration triggers; `test_monetary_numeric_precision_and_immutable_posted_history` | **Verified** |
| **Separation of Duties** | Dual-actor `CHECK` constraints on `approval_decisions` and `deletion_records`; RBAC permissions split preparer vs approver. | `operations.py`, `governance.py`, `_seed_rbac()`; `test_seeded_rbac_separation_of_duties`, `test_invalid_state_transitions_and_separation_of_duties` | **Verified** |
| **AI Isolation** | `investigation_records` requires `untrusted_input_isolated = TRUE` and `is_ai_advisory = TRUE`. | `InvestigationRecord`; `test_invalid_state_transitions_and_separation_of_duties` | **Verified** |
| **Legal Hold Protection** | `trg_documents_legal_hold` blocks `DELETE` and `deleted_at` updates when `legal_hold = true`. | `trg_documents_legal_hold`; `test_legal_hold_and_retention_deletion_controls` | **Verified** |
| **Local Network Exposure** | `docker-compose.yml` binds PostgreSQL port strictly to `127.0.0.1` and enforces `scram-sha-256`. | `backend/docker-compose.yml` | **Verified (Static)** |

## 2. Phase 1 Audit Observations & Hardening Recommendations

These items were identified during the Phase 1 implementation audit and are documented without modifying working Phase 1 database components:

1. **Global Catalog Grants (`permissions`, `role_permissions`, `alembic_version`)**:
   - The conditional grant block (`GRANT SELECT, INSERT, UPDATE ON ALL TABLES IN SCHEMA public TO clientvault_app`) runs after table creation, granting `INSERT` and `UPDATE` on `permissions`, `role_permissions`, and `alembic_version` (none of which have RLS). In Phase 2 production hardening, explicitly `REVOKE INSERT, UPDATE ON permissions, role_permissions, alembic_version FROM clientvault_app`.
2. **Role Tenant Scoping on `firm_memberships.role_id`**:
   - Because `roles.firm_id` is nullable (system roles), `firm_memberships.role_id -> roles.id` is a single-column FK. Phase 2 membership APIs must validate that `role.firm_id IS NULL OR role.firm_id = membership.firm_id`.
3. **Immutable Tenant/Period Columns on Posted Financials**:
   - `cv_enforce_financial_immutability()` protects `amount`, `currency`, `direction`, `transaction_date`, `external_transaction_ref`, `raw_payload_hash`, and `financial_account_id` on posted `transactions` (and equivalent fields on `ledger_entries`). Phase 2 services should also treat `client_id` and `period_id` as immutable once posted.
4. **Composite FKs with `ON DELETE SET NULL`**:
   - Five membership reference FKs (`fk_checklist_owner`, `fk_recon_run_actor`, `fk_exc_assignee`, `fk_inv_actor`, `fk_assign_to`) specify `ondelete="SET NULL"` on composite `(firm_id, <membership_id>)`. Because `firm_id` is `NOT NULL`, hard-deleting a referenced `firm_memberships` row would fail with a `NOT NULL` error unless PG 15 column-targeted `SET NULL (col)` were used; in practice, memberships are revoked via `status = 'revoked'` rather than deleted.
5. **Docker Compose Bootstrap Role**:
   - `backend/docker-compose.yml` initializes `POSTGRES_USER=${POSTGRES_USER:-clientvault_migrator}`, which the official `postgres:15-alpine` entrypoint creates as a superuser. Operators must provision `clientvault_app` as `NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS` and demote `clientvault_migrator` after `pgcrypto` installation.
6. **Live Docker Compose Runtime**:
   - Live container execution via Docker Compose could not be verified in this environment because the Docker daemon socket is unavailable (**BLOCKED BY ENVIRONMENT**). Native PostgreSQL 15.18 verification passed independently.
