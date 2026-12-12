# Database Integration & Phase 1 Handoff Resolution (Phase 2)

## 1. Reuse of Phase 1 Database Foundation

Phase 2 integrates directly with `backend/app/db/` without duplicating connection pools, metadata, or tenant-context mechanisms:
- **Settings Bridge**: `AppSettings.to_database_settings()` populates Phase 1's `DatabaseSettings`.
- **Engine & Pool Lifecycle**: `create_app()` initializes the SQLAlchemy `Engine` via `engine_from_settings()` (`pool_pre_ping=True`, `checkin` hook running `RESET app.current_firm_id`) and disposes it cleanly in `lifespan` shutdown.
- **Single Tenant-Context Boundary**: `open_tenant_db_session(container, firm_id)` in `backend/app/api/dependencies/container.py` wraps Phase 1's `tenant_session()`, guaranteeing:
  1. `uuid.UUID` type validation.
  2. Explicit ACID transaction block (`with session.begin():`).
  3. Parameterized transaction-local `SELECT set_config('app.current_firm_id', :firm_id, true)`.
  4. Automatic commit on success, rollback on exception, and `RESET app.current_firm_id` on pool checkin.
- **Repository Guard**: `TenantScopedRepository` verifies `current_setting('app.current_firm_id', true)` matches `self.firm_id` before issuing parameterized queries.

## 2. Connection Invalidation & Concurrency

- `pool_pre_ping=True` validates pooled connections before checkout, recovering transparently after server-side backend termination (`pg_terminate_backend`) or idle socket drops.
- Concurrent requests use independent DBAPI connections from `QueuePool` (`pool_size`, `max_overflow`), with transaction-local `is_local=true` GUCs preventing cross-request tenant bleed.

## 3. Resolution of Phase 1 Handoff Observations (`07-security-checklist.md`)

1. **Global Catalog & Migration Table Privileges (Migration `20261212_0002`)**:
   - Added additive Alembic revision [20261212_0002_phase2_role_grant_hardening.py](file:///home/rajanya/ADMIN/Projects/clientvault/backend/alembic/versions/20261212_0002_phase2_role_grant_hardening.py) (`down_revision = "20261209_0001"`).
   - Executes `REVOKE INSERT, UPDATE, DELETE ON permissions, role_permissions FROM clientvault_app` and `REVOKE INSERT, UPDATE, DELETE ON alembic_version FROM clientvault_app` (with clean symmetric `downgrade()`).
   - Verified in `test_role_grant_hardening_migration_0002`: `clientvault_app` retains read access to `permissions`/`role_permissions`, while writes fail with `ProgrammingError`.
2. **Role Tenant Scoping (`firm_memberships.role_id`)**:
   - Implemented `MembershipGovernanceRepository.verify_role_assignable()`, validating `role.firm_id IS NULL OR role.firm_id == firm_id` and raising `PolicyViolationError` on cross-tenant roles.
3. **Posted Transaction Scope Immutability**:
   - Implemented `MembershipGovernanceRepository.assert_posted_transaction_scope_immutable()`, prohibiting `client_id` or `period_id` reassignment on `posted`/`reconciled`/`reversed` transactions alongside Phase 1 triggers.
4. **Membership Revocation vs. Hard Deletion**:
   - Implemented `MembershipGovernanceRepository.revoke_membership()`, transitioning `FirmMembership.status = 'revoked'` rather than deleting rows referenced by composite `ON DELETE SET NULL` FKs.
5. **Docker Compose Bootstrap Role**:
   - Operational note retained from Phase 1: `clientvault_app` must be provisioned as `NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS` and `clientvault_migrator` demoted after initial `pgcrypto` bootstrap.
