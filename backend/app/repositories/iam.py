"""Phase 3 IAM repositories isolating parameterized SQLAlchemy operations."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app.core.exceptions import ConflictError, NotFoundError, PolicyViolationError
from app.db.models.iam import (
    FirmInvitation,
    UserAuthToken,
    UserMfaConfig,
    UserMfaRecoveryCode,
    UserSession,
)
from app.db.models.tenant import Firm, FirmMembership, Permission, Role, RolePermission, User


class UserRepository:
    """Identity persistence operations on global users table."""

    @staticmethod
    def normalize_email(email: str) -> str:
        return email.strip().lower()

    @classmethod
    def get_by_email(cls, session: Session, email: str) -> User | None:
        normalized = cls.normalize_email(email)
        return session.execute(
            select(User).where(User.email == normalized)
        ).scalar_one_or_none()

    @staticmethod
    def get_by_id(session: Session, user_id: uuid.UUID) -> User | None:
        return session.execute(
            select(User).where(User.id == user_id)
        ).scalar_one_or_none()

    @classmethod
    def create_user(
        cls,
        session: Session,
        *,
        email: str,
        full_name: str,
        password_hash: str,
        status: str = "pending_verification",
        email_verified_at: datetime | None = None,
    ) -> User:
        user = User(
            email=cls.normalize_email(email),
            full_name=full_name.strip(),
            password_hash=password_hash,
            password_algo="argon2id",
            mfa_enabled=False,
            status=status,
            email_verified_at=email_verified_at,
            password_changed_at=datetime.now(timezone.utc),
        )
        session.add(user)
        session.flush()
        return user


class SessionRepository:
    """Persistence for opaque server-side sessions with atomic revocation and rotation."""

    @staticmethod
    def create_session(
        session: Session,
        *,
        user_id: uuid.UUID,
        token_hash: str,
        csrf_token_hash: str,
        active_firm_id: uuid.UUID | None,
        active_membership_id: uuid.UUID | None,
        mfa_verified: bool,
        mfa_pending: bool,
        ip_hash: str | None,
        user_agent: str | None,
        remember_me: bool,
        idle_expires_at: datetime,
        absolute_expires_at: datetime,
    ) -> UserSession:
        record = UserSession(
            user_id=user_id,
            token_hash=token_hash,
            csrf_token_hash=csrf_token_hash,
            active_firm_id=active_firm_id,
            active_membership_id=active_membership_id,
            mfa_verified=mfa_verified,
            mfa_pending=mfa_pending,
            ip_hash=ip_hash,
            user_agent=user_agent[:255] if user_agent else None,
            remember_me=remember_me,
            idle_expires_at=idle_expires_at,
            absolute_expires_at=absolute_expires_at,
            last_seen_at=datetime.now(timezone.utc),
        )
        session.add(record)
        session.flush()
        return record

    @staticmethod
    def get_by_token_hash(session: Session, token_hash: str) -> UserSession | None:
        return session.execute(
            select(UserSession).where(UserSession.token_hash == token_hash)
        ).scalar_one_or_none()

    @staticmethod
    def get_by_id_for_user(
        session: Session, *, session_id: uuid.UUID, user_id: uuid.UUID
    ) -> UserSession | None:
        return session.execute(
            select(UserSession).where(
                UserSession.id == session_id,
                UserSession.user_id == user_id,
            )
        ).scalar_one_or_none()

    @staticmethod
    def list_user_sessions(
        session: Session, user_id: uuid.UUID, *, include_revoked: bool = False
    ) -> list[UserSession]:
        stmt = select(UserSession).where(UserSession.user_id == user_id)
        if not include_revoked:
            stmt = stmt.where(UserSession.revoked_at.is_(None))
        stmt = stmt.order_by(UserSession.created_at.desc())
        return list(session.execute(stmt).scalars().all())

    @staticmethod
    def rotate_session_tokens(
        session: Session,
        user_session: UserSession,
        *,
        new_token_hash: str,
        new_csrf_hash: str,
        idle_expires_at: datetime,
        absolute_expires_at: datetime | None = None,
        active_firm_id: uuid.UUID | None = None,
        active_membership_id: uuid.UUID | None = None,
        update_firm_context: bool = False,
        mfa_verified: bool | None = None,
        mfa_pending: bool | None = None,
    ) -> UserSession:
        user_session.token_hash = new_token_hash
        user_session.csrf_token_hash = new_csrf_hash
        user_session.idle_expires_at = idle_expires_at
        if absolute_expires_at is not None:
            user_session.absolute_expires_at = absolute_expires_at
        if update_firm_context:
            user_session.active_firm_id = active_firm_id
            user_session.active_membership_id = active_membership_id
        if mfa_verified is not None:
            user_session.mfa_verified = mfa_verified
        if mfa_pending is not None:
            user_session.mfa_pending = mfa_pending
        user_session.last_seen_at = datetime.now(timezone.utc)
        session.flush()
        return user_session

    @staticmethod
    def revoke_session_by_id(
        session: Session,
        *,
        session_id: uuid.UUID,
        user_id: uuid.UUID,
        reason: str,
    ) -> bool:
        now = datetime.now(timezone.utc)
        result = session.execute(
            update(UserSession)
            .where(
                UserSession.id == session_id,
                UserSession.user_id == user_id,
                UserSession.revoked_at.is_(None),
            )
            .values(revoked_at=now, revocation_reason=reason, updated_at=now)
            .returning(UserSession.id)
        )
        return result.scalar_one_or_none() is not None

    @staticmethod
    def revoke_all_user_sessions(
        session: Session,
        *,
        user_id: uuid.UUID,
        reason: str,
        except_session_id: uuid.UUID | None = None,
    ) -> int:
        now = datetime.now(timezone.utc)
        stmt = (
            update(UserSession)
            .where(UserSession.user_id == user_id, UserSession.revoked_at.is_(None))
            .values(revoked_at=now, revocation_reason=reason, updated_at=now)
        )
        if except_session_id is not None:
            stmt = stmt.where(UserSession.id != except_session_id)
        result = session.execute(stmt.returning(UserSession.id))
        return len(result.scalars().all())

    @staticmethod
    def revoke_firm_user_sessions(
        session: Session,
        *,
        user_id: uuid.UUID,
        firm_id: uuid.UUID,
        reason: str,
    ) -> int:
        now = datetime.now(timezone.utc)
        result = session.execute(
            update(UserSession)
            .where(
                UserSession.user_id == user_id,
                UserSession.active_firm_id == firm_id,
                UserSession.revoked_at.is_(None),
            )
            .values(revoked_at=now, revocation_reason=reason, updated_at=now)
            .returning(UserSession.id)
        )
        return len(result.scalars().all())


class AuthTokenRepository:
    """Single-use hashed tokens for email verification and password reset."""

    @staticmethod
    def invalidate_pending(
        session: Session, *, user_id: uuid.UUID, purpose: str
    ) -> None:
        now = datetime.now(timezone.utc)
        session.execute(
            update(UserAuthToken)
            .where(
                UserAuthToken.user_id == user_id,
                UserAuthToken.token_purpose == purpose,
                UserAuthToken.consumed_at.is_(None),
            )
            .values(consumed_at=now)
        )

    @staticmethod
    def create_token(
        session: Session,
        *,
        user_id: uuid.UUID,
        purpose: str,
        token_hash: str,
        expires_at: datetime,
    ) -> UserAuthToken:
        record = UserAuthToken(
            user_id=user_id,
            token_purpose=purpose,
            token_hash=token_hash,
            expires_at=expires_at,
        )
        session.add(record)
        session.flush()
        return record

    @staticmethod
    def consume_token(
        session: Session, *, purpose: str, token_hash: str
    ) -> UserAuthToken | None:
        now = datetime.now(timezone.utc)
        return session.execute(
            update(UserAuthToken)
            .where(
                UserAuthToken.token_hash == token_hash,
                UserAuthToken.token_purpose == purpose,
                UserAuthToken.consumed_at.is_(None),
                UserAuthToken.expires_at > now,
            )
            .values(consumed_at=now)
            .returning(UserAuthToken)
        ).scalar_one_or_none()


class MfaRepository:
    """Persistence for encrypted TOTP configs and single-use recovery codes."""

    @staticmethod
    def get_by_user_id(session: Session, user_id: uuid.UUID) -> UserMfaConfig | None:
        return session.execute(
            select(UserMfaConfig).where(UserMfaConfig.user_id == user_id)
        ).scalar_one_or_none()

    @staticmethod
    def upsert_pending_totp(
        session: Session,
        *,
        user_id: uuid.UUID,
        encrypted_secret: str,
        encryption_key_id: str,
    ) -> UserMfaConfig:
        existing = MfaRepository.get_by_user_id(session, user_id)
        if existing is not None:
            if not existing.is_pending and existing.disabled_at is None:
                raise ConflictError("MFA is already active for this account")
            existing.encrypted_secret = encrypted_secret
            existing.encryption_key_id = encryption_key_id
            existing.is_pending = True
            existing.enabled_at = None
            existing.disabled_at = None
            existing.last_verified_step = None
            session.flush()
            return existing

        cfg = UserMfaConfig(
            user_id=user_id,
            method="totp",
            encrypted_secret=encrypted_secret,
            encryption_key_id=encryption_key_id,
            is_pending=True,
        )
        session.add(cfg)
        session.flush()
        return cfg

    @staticmethod
    def replace_recovery_codes(
        session: Session, *, user_id: uuid.UUID, code_hashes: list[str]
    ) -> None:
        now = datetime.now(timezone.utc)
        session.execute(
            update(UserMfaRecoveryCode)
            .where(
                UserMfaRecoveryCode.user_id == user_id,
                UserMfaRecoveryCode.revoked_at.is_(None),
                UserMfaRecoveryCode.used_at.is_(None),
            )
            .values(revoked_at=now)
        )
        for ch in code_hashes:
            session.add(UserMfaRecoveryCode(user_id=user_id, code_hash=ch))
        session.flush()

    @staticmethod
    def consume_recovery_code(
        session: Session, *, user_id: uuid.UUID, code_hash: str
    ) -> bool:
        now = datetime.now(timezone.utc)
        row = session.execute(
            update(UserMfaRecoveryCode)
            .where(
                UserMfaRecoveryCode.user_id == user_id,
                UserMfaRecoveryCode.code_hash == code_hash,
                UserMfaRecoveryCode.used_at.is_(None),
                UserMfaRecoveryCode.revoked_at.is_(None),
            )
            .values(used_at=now)
            .returning(UserMfaRecoveryCode.id)
        ).scalar_one_or_none()
        return row is not None

    @staticmethod
    def count_unused_recovery_codes(session: Session, user_id: uuid.UUID) -> int:
        rows = session.execute(
            select(UserMfaRecoveryCode.id).where(
                UserMfaRecoveryCode.user_id == user_id,
                UserMfaRecoveryCode.used_at.is_(None),
                UserMfaRecoveryCode.revoked_at.is_(None),
            )
        ).scalars().all()
        return len(rows)

    @staticmethod
    def revoke_all_recovery_codes(session: Session, user_id: uuid.UUID) -> None:
        now = datetime.now(timezone.utc)
        session.execute(
            update(UserMfaRecoveryCode)
            .where(
                UserMfaRecoveryCode.user_id == user_id,
                UserMfaRecoveryCode.revoked_at.is_(None),
                UserMfaRecoveryCode.used_at.is_(None),
            )
            .values(revoked_at=now)
        )


class InvitationRepository:
    """Tenant-scoped firm invitation repository."""

    @staticmethod
    def create_invitation(
        session: Session,
        *,
        firm_id: uuid.UUID,
        email: str,
        role_id: uuid.UUID,
        invited_by_membership_id: uuid.UUID,
        token_hash: str,
        expires_at: datetime,
    ) -> FirmInvitation:
        inv = FirmInvitation(
            firm_id=firm_id,
            email=email.strip().lower(),
            role_id=role_id,
            invited_by_membership_id=invited_by_membership_id,
            token_hash=token_hash,
            status="pending",
            expires_at=expires_at,
        )
        session.add(inv)
        session.flush()
        return inv

    @staticmethod
    def get_by_token_hash(session: Session, token_hash: str) -> FirmInvitation | None:
        return session.execute(
            select(FirmInvitation).where(FirmInvitation.token_hash == token_hash)
        ).scalar_one_or_none()

    @staticmethod
    def mark_accepted(
        session: Session,
        *,
        invitation_id: uuid.UUID,
        firm_id: uuid.UUID,
        accepted_by_user_id: uuid.UUID,
    ) -> FirmInvitation | None:
        now = datetime.now(timezone.utc)
        return session.execute(
            update(FirmInvitation)
            .where(
                FirmInvitation.id == invitation_id,
                FirmInvitation.firm_id == firm_id,
                FirmInvitation.status == "pending",
                FirmInvitation.expires_at > now,
            )
            .values(
                status="accepted",
                accepted_by_user_id=accepted_by_user_id,
                accepted_at=now,
                updated_at=now,
            )
            .returning(FirmInvitation)
        ).scalar_one_or_none()


class RbacRepository:
    """Queries and updates roles, role_permissions, and firm_memberships under FORCE RLS."""

    @staticmethod
    def list_user_memberships_with_firms(
        session: Session, user_id: uuid.UUID
    ) -> list[tuple[FirmMembership, Firm, Role]]:
        """Must be called inside user_scoped_session(user_id)."""
        stmt = (
            select(FirmMembership, Firm, Role)
            .join(Firm, Firm.id == FirmMembership.firm_id)
            .join(Role, Role.id == FirmMembership.role_id)
            .where(FirmMembership.user_id == user_id)
            .order_by(Firm.firm_code.asc())
        )
        return list(session.execute(stmt).all())

    @staticmethod
    def get_membership_with_permissions(
        session: Session, *, firm_id: uuid.UUID, user_id: uuid.UUID
    ) -> tuple[FirmMembership, Firm, Role, frozenset[str]] | None:
        """Must be called inside tenant_session(firm_id)."""
        row = session.execute(
            select(FirmMembership, Firm, Role)
            .join(Firm, Firm.id == FirmMembership.firm_id)
            .join(Role, Role.id == FirmMembership.role_id)
            .where(
                FirmMembership.firm_id == firm_id,
                FirmMembership.user_id == user_id,
            )
        ).one_or_none()
        if row is None:
            return None
        membership, firm, role = row
        perms = set(
            session.execute(
                select(Permission.code)
                .join(RolePermission, RolePermission.permission_id == Permission.id)
                .where(RolePermission.role_id == role.id)
            )
            .scalars()
            .all()
        )
        return membership, firm, role, frozenset(perms)

    @staticmethod
    def get_role_permissions(session: Session, role_id: uuid.UUID) -> frozenset[str]:
        rows = (
            session.execute(
                select(Permission.code)
                .join(RolePermission, RolePermission.permission_id == Permission.id)
                .where(RolePermission.role_id == role_id)
            )
            .scalars()
            .all()
        )
        return frozenset(rows)

    @staticmethod
    def get_membership_by_id(
        session: Session, *, firm_id: uuid.UUID, membership_id: uuid.UUID
    ) -> FirmMembership | None:
        return session.execute(
            select(FirmMembership).where(
                FirmMembership.firm_id == firm_id,
                FirmMembership.id == membership_id,
            )
        ).scalar_one_or_none()

    @staticmethod
    def get_role_by_id(session: Session, role_id: uuid.UUID) -> Role | None:
        return session.execute(
            select(Role).where(Role.id == role_id)
        ).scalar_one_or_none()

    @staticmethod
    def create_custom_role(
        session: Session,
        *,
        firm_id: uuid.UUID,
        code: str,
        name: str,
        description: str | None,
    ) -> Role:
        role = Role(
            firm_id=firm_id,
            code=code.strip().lower(),
            name=name.strip(),
            description=description,
            is_system=False,
        )
        session.add(role)
        session.flush()
        return role

    @staticmethod
    def assign_permission_to_role(
        session: Session, *, firm_id: uuid.UUID, role_id: uuid.UUID, permission_code: str
    ) -> None:
        role = RbacRepository.get_role_by_id(session, role_id)
        if role is None:
            raise NotFoundError("Role was not found")
        if role.is_system or role.firm_id is None or role.firm_id != firm_id:
            raise PolicyViolationError(
                "System roles and cross-firm roles cannot be modified"
            )
        perm = session.execute(
            select(Permission).where(Permission.code == permission_code)
        ).scalar_one_or_none()
        if perm is None:
            raise NotFoundError(f"Permission '{permission_code}' does not exist")
        existing = session.execute(
            select(RolePermission).where(
                RolePermission.role_id == role.id,
                RolePermission.permission_id == perm.id,
            )
        ).scalar_one_or_none()
        if existing is None:
            session.add(RolePermission(role_id=role.id, permission_id=perm.id))
            session.flush()

    @staticmethod
    def revoke_permission_from_role(
        session: Session, *, firm_id: uuid.UUID, role_id: uuid.UUID, permission_code: str
    ) -> None:
        role = RbacRepository.get_role_by_id(session, role_id)
        if role is None:
            raise NotFoundError("Role was not found")
        if role.is_system or role.firm_id is None or role.firm_id != firm_id:
            raise PolicyViolationError(
                "System roles and cross-firm roles cannot be modified"
            )
        perm = session.execute(
            select(Permission).where(Permission.code == permission_code)
        ).scalar_one_or_none()
        if perm is None:
            raise NotFoundError(f"Permission '{permission_code}' does not exist")
        session.execute(
            delete(RolePermission).where(
                RolePermission.role_id == role.id,
                RolePermission.permission_id == perm.id,
            )
        )
        session.flush()
