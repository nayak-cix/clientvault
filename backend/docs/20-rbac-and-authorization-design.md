# RBAC and Authorization Design (Phase 3)

## 1. Deny-by-Default Authorization Model

`AuthorizationService.authorize(ctx, required_permission, target_firm_id)` (`backend/app/services/authorization_service.py`) enforces six mandatory checks before any protected operation executes:

1. **Authenticated Session**: Valid non-revoked, non-expired opaque session (`not ctx.mfa_pending`).
2. **Active Verified Identity**: `user.status == 'active'`, `email_verified_at IS NOT NULL`, `suspended_at IS NULL`, `deactivated_at IS NULL`.
3. **Active Firm Context**: `ctx.active_firm_id` and `ctx.active_membership_id` are present.
4. **Live Membership & Firm Check**: On every authenticated request, `AuthService.authenticate_session()` re-queries `RbacRepository.get_membership_with_permissions()` inside `tenant_session(active_firm_id)` under PostgreSQL `FORCE ROW LEVEL SECURITY`. Suspended or revoked memberships immediately revoke the session and return `401`.
5. **Required Permission**: `required_permission in ctx.permissions` (evaluated from `role_permissions` + `permissions`).
6. **Tenant Scope Alignment**: `target_firm_id` (if supplied) must match `ctx.active_firm_id`, and database operations execute solely through `tenant_session(active_firm_id)`.

## 2. System Roles vs. Firm Custom Roles

- **System Roles (`firm_id IS NULL`, `is_system = TRUE`)**: `firm_admin`, `partner_approver`, `senior_accountant`, `staff_preparer`, `read_only_auditor` seeded in Phase 1.
  - Immutable at both the service layer (`RbacRepository` rejects modification) and PostgreSQL RLS layer (`rls_roles_update` / `rls_role_permissions_firm_insert` / `rls_role_permissions_firm_delete` require `roles.firm_id IS NOT NULL AND roles.firm_id = current_firm_id`).
- **Firm Custom Roles (`firm_id = active_firm_id`, `is_system = FALSE`)**:
  - Created via `POST /api/v1/auth/roles` and modified via `/api/v1/auth/roles/{role_id}/permissions` only by members holding `users:manage` in that firm.
  - Cross-firm custom roles are invisible and unmodifiable under `FORCE ROW LEVEL SECURITY`.

## 3. Anti-Privilege-Escalation Guardrails

- **No Self-Role Elevation**: `assign_membership_role` blocks users from modifying their own `FirmMembership.role_id`.
- **Permission Subset Rule**: An administrator cannot invite a member with, assign a membership to, or grant a permission for a role containing permissions the administrator does not hold (`target_perms.issubset(ctx.permissions)`).
- **Cross-Firm Role Isolation**: `MembershipGovernanceRepository.verify_role_assignable()` verifies `role.firm_id IS NULL OR role.firm_id == firm_id`.
- **Multi-Firm Account Isolation**: An administrator in Firm A cannot globally suspend or deactivate a `User` who holds active memberships in another firm; they must revoke the Firm A membership instead (`POST /api/v1/auth/memberships/{id}/revoke`).
