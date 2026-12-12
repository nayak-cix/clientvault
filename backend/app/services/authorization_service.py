"""Deny-by-default RBAC authorization, invitation provisioning, and lifecycle governance."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Sequence

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import AppSettings
from app.core.exceptions import (
    AuthenticationError,
    AuthorizationError,
    ConflictError,
    NotFoundError,
    PolicyViolationError,
    ValidationError,
)
from app.db.models.iam import FirmInvitation
from app.db.models.tenant import FirmMembership, Role
from app.db.session import invitation_token_session, tenant_session, user_scoped_session
from app.repositories.base import MembershipGovernanceRepository
from app.repositories.iam import (
    InvitationRepository,
    RbacRepository,
    SessionRepository,
    UserRepository,
)
from app.security.audit import AuditService
from app.security.notifications import EmailDispatchRecord, EmailNotificationProvider
from app.security.passwords import PasswordHasherService
from app.security.tokens import generate_opaque_token, hash_token
from app.services.auth_service import AuthContext


class AuthorizationService:
    """Enforces deny-by-default RBAC and manages invitations, roles, and account lifecycle."""

    def __init__(
        self,
        *,
        session_factory: sessionmaker[Session],
        settings: AppSettings,
        password_hasher: PasswordHasherService,
        email_provider: EmailNotificationProvider,
    ) -> None:
        self._session_factory = session_factory
        self._settings = settings
        self._hasher = password_hasher
        self._email_provider = email_provider

    @staticmethod
    def authorize(
        ctx: AuthContext,
        *,
        required_permission: str | None = None,
        target_firm_id: uuid.UUID | None = None,
    ) -> None:
        """Deny-by-default service-boundary authorization evaluator."""
        if ctx.mfa_pending:
            raise AuthenticationError("MFA verification is required")
        if ctx.user_status != "active" or not ctx.email_verified:
            raise AuthorizationError("Active verified account is required")
        if ctx.active_firm_id is None or ctx.active_membership_id is None:
            raise AuthorizationError("An active firm context must be selected")
        if target_firm_id is not None and ctx.active_firm_id != target_firm_id:
            raise AuthorizationError("Cross-firm access denied")
        if required_permission is not None and required_permission not in ctx.permissions:
            raise AuthorizationError(
                f"Missing required permission '{required_permission}'"
            )

    @staticmethod
    def authorize_any(
        ctx: AuthContext,
        *,
        required_permissions: Sequence[str],
        target_firm_id: uuid.UUID | None = None,
    ) -> None:
        """Deny-by-default authorization requiring at least one allowed permission."""
        AuthorizationService.authorize(ctx, target_firm_id=target_firm_id)
        if not any(perm in ctx.permissions for perm in required_permissions):
            raise AuthorizationError(
                "Missing required permission for this operation"
            )

    def _assert_no_privilege_escalation(
        self,
        session: Session,
        *,
        ctx: AuthContext,
        target_role_id: uuid.UUID,
    ) -> Role:
        """Prevent cross-firm role assignment and assigning permissions the actor lacks."""
        firm_id = ctx.active_firm_id
        assert firm_id is not None
        role = MembershipGovernanceRepository.verify_role_assignable(
            session, firm_id=firm_id, role_id=target_role_id
        )
        target_perms = RbacRepository.get_role_permissions(session, role.id)
        if not target_perms.issubset(ctx.permissions):
            raise PolicyViolationError(
                "Cannot assign a role containing permissions you do not possess"
            )
        return role

    def invite_member(
        self,
        ctx: AuthContext,
        *,
        email: str,
        role_id: uuid.UUID,
    ) -> tuple[FirmInvitation, str]:
        self.authorize(ctx, required_permission="users:manage")
        firm_id = ctx.active_firm_id
        assert firm_id is not None and ctx.active_membership_id is not None

        raw_token = generate_opaque_token(32)
        expires_at = datetime.now(timezone.utc) + timedelta(
            hours=self._settings.invitation_ttl_hours
        )
        normalized_email = UserRepository.normalize_email(email)

        with tenant_session(self._session_factory, firm_id) as ts:
            role = self._assert_no_privilege_escalation(
                ts, ctx=ctx, target_role_id=role_id
            )
            inv = InvitationRepository.create_invitation(
                ts,
                firm_id=firm_id,
                email=normalized_email,
                role_id=role.id,
                invited_by_membership_id=ctx.active_membership_id,
                token_hash=hash_token(raw_token),
                expires_at=expires_at,
            )
            AuditService.record_firm_audit_event(
                ts,
                firm_id=firm_id,
                actor_user_id=ctx.user_id,
                actor_membership_id=ctx.active_membership_id,
                actor_role=ctx.active_role_code or "firm_admin",
                action="membership.invited",
                entity_type="firm_invitation",
                entity_id=inv.id,
                new_state_ref={"email": normalized_email, "role_code": role.code},
            )

        self._email_provider.send(
            EmailDispatchRecord(
                recipient_email=normalized_email,
                template_name="firm_invitation",
                subject="You have been invited to ClientVault",
                action_token=raw_token,
                metadata={"firm_id": str(firm_id)},
            )
        )
        return inv, raw_token

    def accept_invitation(
        self,
        *,
        token: str,
        full_name: str | None = None,
        password: str | None = None,
    ) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
        """Accept an admin invitation: creates or links user, assigns invited role only."""
        token_digest = hash_token(token.strip())
        with invitation_token_session(self._session_factory, token_digest) as isess:
            inv = InvitationRepository.get_by_token_hash(isess, token_digest)
            if inv is None or inv.status != "pending" or inv.expires_at <= datetime.now(timezone.utc):
                raise ValidationError("Invitation token is invalid or expired")
            inv_id = inv.id
            firm_id = inv.firm_id
            inv_email = inv.email
            role_id = inv.role_id

        # Create or verify user identity outside tenant RLS (users is global)
        pw_hash = self._hasher.hash_password(password) if password is not None else None
        now = datetime.now(timezone.utc)

        user_session = self._session_factory()
        try:
            with user_session.begin():
                user = UserRepository.get_by_email(user_session, inv_email)
                if user is None:
                    if not full_name or not full_name.strip() or pw_hash is None:
                        raise ValidationError(
                            "full_name and password are required to register an invited account"
                        )
                    user = UserRepository.create_user(
                        user_session,
                        email=inv_email,
                        full_name=full_name,
                        password_hash=pw_hash,
                        status="active",
                        email_verified_at=now,  # Verified via private invitation token delivery
                    )
                else:
                    if user.deactivated_at is not None or user.status == "disabled":
                        raise PolicyViolationError("Account is disabled")
                    if user.email_verified_at is None:
                        user.email_verified_at = now
                    if user.status == "pending_verification":
                        user.status = "active"
                user_id = user.id
        finally:
            user_session.close()

        with tenant_session(self._session_factory, firm_id) as ts:
            accepted = InvitationRepository.mark_accepted(
                ts,
                invitation_id=inv_id,
                firm_id=firm_id,
                accepted_by_user_id=user_id,
            )
            if accepted is None:
                raise ConflictError("Invitation has already been accepted or expired")

            membership = FirmMembership(
                firm_id=firm_id,
                user_id=user_id,
                role_id=role_id,
                status="active",
                joined_at=now,
            )
            ts.add(membership)
            try:
                ts.flush()
            except IntegrityError as exc:
                raise ConflictError("User already holds a membership in this firm") from exc

            AuditService.record_firm_audit_event(
                ts,
                firm_id=firm_id,
                actor_user_id=user_id,
                actor_membership_id=membership.id,
                actor_role="invited_member",
                action="membership.invitation_accepted",
                entity_type="firm_membership",
                entity_id=membership.id,
                new_state_ref={"invitation_id": str(inv_id), "role_id": str(role_id)},
            )
            membership_id = membership.id

        return user_id, firm_id, membership_id

    def assign_membership_role(
        self,
        ctx: AuthContext,
        *,
        membership_id: uuid.UUID,
        new_role_id: uuid.UUID,
    ) -> FirmMembership:
        self.authorize(ctx, required_permission="users:manage")
        firm_id = ctx.active_firm_id
        assert firm_id is not None

        with tenant_session(self._session_factory, firm_id) as ts:
            membership = RbacRepository.get_membership_by_id(
                ts, firm_id=firm_id, membership_id=membership_id
            )
            if membership is None:
                raise NotFoundError("Firm membership was not found")
            if membership.user_id == ctx.user_id:
                raise PolicyViolationError("Users cannot modify their own role assignment")

            new_role = self._assert_no_privilege_escalation(
                ts, ctx=ctx, target_role_id=new_role_id
            )
            old_role_id = str(membership.role_id)
            membership.role_id = new_role.id
            ts.flush()

            AuditService.record_firm_audit_event(
                ts,
                firm_id=firm_id,
                actor_user_id=ctx.user_id,
                actor_membership_id=ctx.active_membership_id,
                actor_role=ctx.active_role_code or "firm_admin",
                action="membership.role_updated",
                entity_type="firm_membership",
                entity_id=membership.id,
                previous_state_ref={"role_id": old_role_id},
                new_state_ref={"role_id": str(new_role.id), "role_code": new_role.code},
            )
            return membership

    def revoke_membership(
        self, ctx: AuthContext, *, membership_id: uuid.UUID
    ) -> FirmMembership:
        self.authorize(ctx, required_permission="users:manage")
        firm_id = ctx.active_firm_id
        assert firm_id is not None

        with tenant_session(self._session_factory, firm_id) as ts:
            membership = MembershipGovernanceRepository.revoke_membership(
                ts, firm_id=firm_id, membership_id=membership_id
            )
            target_user_id = membership.user_id
            AuditService.record_firm_audit_event(
                ts,
                firm_id=firm_id,
                actor_user_id=ctx.user_id,
                actor_membership_id=ctx.active_membership_id,
                actor_role=ctx.active_role_code or "firm_admin",
                action="membership.revoked",
                entity_type="firm_membership",
                entity_id=membership.id,
                new_state_ref={"status": "revoked"},
            )

        sess = self._session_factory()
        try:
            with sess.begin():
                SessionRepository.revoke_firm_user_sessions(
                    sess,
                    user_id=target_user_id,
                    firm_id=firm_id,
                    reason="membership_revoked",
                )
        finally:
            sess.close()

        return membership

    def create_custom_role(
        self,
        ctx: AuthContext,
        *,
        code: str,
        name: str,
        description: str | None = None,
    ) -> Role:
        self.authorize(ctx, required_permission="users:manage")
        firm_id = ctx.active_firm_id
        assert firm_id is not None

        with tenant_session(self._session_factory, firm_id) as ts:
            try:
                role = RbacRepository.create_custom_role(
                    ts, firm_id=firm_id, code=code, name=name, description=description
                )
            except IntegrityError as exc:
                raise ConflictError("Role code already exists for this firm") from exc
            AuditService.record_firm_audit_event(
                ts,
                firm_id=firm_id,
                actor_user_id=ctx.user_id,
                actor_membership_id=ctx.active_membership_id,
                actor_role=ctx.active_role_code or "firm_admin",
                action="role.created",
                entity_type="role",
                entity_id=role.id,
                new_state_ref={"code": role.code},
            )
            return role

    def grant_role_permission(
        self, ctx: AuthContext, *, role_id: uuid.UUID, permission_code: str
    ) -> None:
        self.authorize(ctx, required_permission="users:manage")
        if permission_code not in ctx.permissions:
            raise PolicyViolationError(
                "Cannot grant a permission you do not possess"
            )
        firm_id = ctx.active_firm_id
        assert firm_id is not None
        with tenant_session(self._session_factory, firm_id) as ts:
            RbacRepository.assign_permission_to_role(
                ts, firm_id=firm_id, role_id=role_id, permission_code=permission_code
            )
            AuditService.record_firm_audit_event(
                ts,
                firm_id=firm_id,
                actor_user_id=ctx.user_id,
                actor_membership_id=ctx.active_membership_id,
                actor_role=ctx.active_role_code or "firm_admin",
                action="role.permission_granted",
                entity_type="role",
                entity_id=role_id,
                new_state_ref={"permission": permission_code},
            )

    def revoke_role_permission(
        self, ctx: AuthContext, *, role_id: uuid.UUID, permission_code: str
    ) -> None:
        self.authorize(ctx, required_permission="users:manage")
        firm_id = ctx.active_firm_id
        assert firm_id is not None
        with tenant_session(self._session_factory, firm_id) as ts:
            RbacRepository.revoke_permission_from_role(
                ts, firm_id=firm_id, role_id=role_id, permission_code=permission_code
            )
            AuditService.record_firm_audit_event(
                ts,
                firm_id=firm_id,
                actor_user_id=ctx.user_id,
                actor_membership_id=ctx.active_membership_id,
                actor_role=ctx.active_role_code or "firm_admin",
                action="role.permission_revoked",
                entity_type="role",
                entity_id=role_id,
                new_state_ref={"permission": permission_code},
            )

    def _ensure_target_in_actor_firm(
        self, firm_id: uuid.UUID, target_user_id: uuid.UUID
    ) -> None:
        with tenant_session(self._session_factory, firm_id) as ts:
            resolved = RbacRepository.get_membership_with_permissions(
                ts, firm_id=firm_id, user_id=target_user_id
            )
            if resolved is None:
                raise NotFoundError("Target user is not a member of this firm")

    def _ensure_no_other_active_firm_memberships(
        self, actor_firm_id: uuid.UUID, target_user_id: uuid.UUID
    ) -> None:
        with user_scoped_session(self._session_factory, target_user_id) as us:
            rows = RbacRepository.list_user_memberships_with_firms(us, target_user_id)
            other_active = [
                f.id
                for m, f, _ in rows
                if f.id != actor_firm_id and m.status == "active" and f.status == "active"
            ]
            if other_active:
                raise PolicyViolationError(
                    "User holds active memberships in other firms; revoke their firm membership instead"
                )

    def suspend_user(self, ctx: AuthContext, *, target_user_id: uuid.UUID) -> None:
        self.authorize(ctx, required_permission="users:manage")
        firm_id = ctx.active_firm_id
        assert firm_id is not None
        if target_user_id == ctx.user_id:
            raise PolicyViolationError("Cannot suspend your own account")
        self._ensure_target_in_actor_firm(firm_id, target_user_id)
        self._ensure_no_other_active_firm_memberships(firm_id, target_user_id)

        now = datetime.now(timezone.utc)
        sess = self._session_factory()
        try:
            with sess.begin():
                user = UserRepository.get_by_id(sess, target_user_id)
                if user is None:
                    raise NotFoundError("User not found")
                user.status = "disabled"
                user.suspended_at = now
                SessionRepository.revoke_all_user_sessions(
                    sess, user_id=target_user_id, reason="account_suspended"
                )
                AuditService.record_security_event(
                    sess,
                    event_type="account.suspended",
                    severity="medium",
                    user_id=target_user_id,
                    firm_id=firm_id,
                )
        finally:
            sess.close()

        with tenant_session(self._session_factory, firm_id) as ts:
            AuditService.record_firm_audit_event(
                ts,
                firm_id=firm_id,
                actor_user_id=ctx.user_id,
                actor_membership_id=ctx.active_membership_id,
                actor_role=ctx.active_role_code or "firm_admin",
                action="account.suspended",
                entity_type="user",
                entity_id=target_user_id,
            )

    def reactivate_user(self, ctx: AuthContext, *, target_user_id: uuid.UUID) -> None:
        self.authorize(ctx, required_permission="users:manage")
        firm_id = ctx.active_firm_id
        assert firm_id is not None
        self._ensure_target_in_actor_firm(firm_id, target_user_id)

        sess = self._session_factory()
        try:
            with sess.begin():
                user = UserRepository.get_by_id(sess, target_user_id)
                if user is None:
                    raise NotFoundError("User not found")
                if user.deactivated_at is not None:
                    raise PolicyViolationError("Permanently deactivated accounts cannot be reactivated")
                user.status = "active"
                user.suspended_at = None
                user.failed_login_attempts = 0
                user.locked_until = None
                AuditService.record_security_event(
                    sess,
                    event_type="account.reactivated",
                    severity="info",
                    user_id=target_user_id,
                    firm_id=firm_id,
                )
        finally:
            sess.close()

        with tenant_session(self._session_factory, firm_id) as ts:
            AuditService.record_firm_audit_event(
                ts,
                firm_id=firm_id,
                actor_user_id=ctx.user_id,
                actor_membership_id=ctx.active_membership_id,
                actor_role=ctx.active_role_code or "firm_admin",
                action="account.reactivated",
                entity_type="user",
                entity_id=target_user_id,
            )

    def deactivate_user(self, ctx: AuthContext, *, target_user_id: uuid.UUID) -> None:
        self.authorize(ctx, required_permission="users:manage")
        firm_id = ctx.active_firm_id
        assert firm_id is not None
        if target_user_id == ctx.user_id:
            raise PolicyViolationError("Cannot deactivate your own account")
        self._ensure_target_in_actor_firm(firm_id, target_user_id)
        self._ensure_no_other_active_firm_memberships(firm_id, target_user_id)

        now = datetime.now(timezone.utc)
        sess = self._session_factory()
        try:
            with sess.begin():
                user = UserRepository.get_by_id(sess, target_user_id)
                if user is None:
                    raise NotFoundError("User not found")
                user.status = "disabled"
                user.deactivated_at = now
                SessionRepository.revoke_all_user_sessions(
                    sess, user_id=target_user_id, reason="account_deactivated"
                )
                AuditService.record_security_event(
                    sess,
                    event_type="account.deactivated",
                    severity="high",
                    user_id=target_user_id,
                    firm_id=firm_id,
                )
        finally:
            sess.close()

        with tenant_session(self._session_factory, firm_id) as ts:
            AuditService.record_firm_audit_event(
                ts,
                firm_id=firm_id,
                actor_user_id=ctx.user_id,
                actor_membership_id=ctx.active_membership_id,
                actor_role=ctx.active_role_code or "firm_admin",
                action="account.deactivated",
                entity_type="user",
                entity_id=target_user_id,
            )

    def admin_revoke_user_sessions(
        self, ctx: AuthContext, *, target_user_id: uuid.UUID
    ) -> int:
        self.authorize(ctx, required_permission="users:manage")
        firm_id = ctx.active_firm_id
        assert firm_id is not None
        self._ensure_target_in_actor_firm(firm_id, target_user_id)

        sess = self._session_factory()
        try:
            with sess.begin():
                count = SessionRepository.revoke_firm_user_sessions(
                    sess,
                    user_id=target_user_id,
                    firm_id=firm_id,
                    reason="admin_terminated",
                )
        finally:
            sess.close()

        with tenant_session(self._session_factory, firm_id) as ts:
            AuditService.record_firm_audit_event(
                ts,
                firm_id=firm_id,
                actor_user_id=ctx.user_id,
                actor_membership_id=ctx.active_membership_id,
                actor_role=ctx.active_role_code or "firm_admin",
                action="auth.admin_sessions_revoked",
                entity_type="user",
                entity_id=target_user_id,
                new_state_ref={"revoked_count": count},
            )
        return count
