"""Authentication, session lifecycle, password recovery, and email verification service."""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session, sessionmaker

from app.core.config import AppSettings
from app.core.exceptions import (
    AuthenticationError,
    PolicyViolationError,
    RateLimitExceededError,
    ValidationError,
)
from app.db.models.tenant import Firm, FirmMembership, User
from app.db.session import tenant_session, user_scoped_session
from app.repositories.iam import (
    AuthTokenRepository,
    RbacRepository,
    SessionRepository,
    UserRepository,
)
from app.security.audit import AuditService
from app.security.notifications import EmailDispatchRecord, EmailNotificationProvider
from app.security.passwords import PasswordHasherService
from app.security.rate_limit import RateLimiter
from app.security.tokens import (
    constant_time_equals,
    generate_opaque_token,
    hash_ip,
    hash_token,
)

logger = logging.getLogger("clientvault.auth")


@dataclass(frozen=True)
class AuthContext:
    """Verified identity, session, active firm, and permission set for the current request."""

    session_id: uuid.UUID
    user_id: uuid.UUID
    email: str
    full_name: str
    user_status: str
    email_verified: bool
    mfa_enabled: bool
    mfa_verified: bool
    mfa_pending: bool
    active_firm_id: uuid.UUID | None
    active_membership_id: uuid.UUID | None
    active_role_code: str | None
    permissions: frozenset[str]
    csrf_token_hash: str


@dataclass(frozen=True)
class LoginOutcome:
    """Result returned by login, firm-context selection, and MFA completion."""

    session_id: uuid.UUID
    raw_session_token: str
    raw_csrf_token: str
    mfa_required: bool
    active_firm_id: uuid.UUID | None
    active_firm_code: str | None
    active_role_code: str | None
    user_id: uuid.UUID
    email: str
    full_name: str
    remember_me: bool
    expires_at: datetime


@dataclass(frozen=True)
class FirmMembershipSummary:
    """Sanitized membership summary for GET /api/v1/auth/memberships."""

    membership_id: uuid.UUID
    firm_id: uuid.UUID
    firm_code: str
    firm_legal_name: str
    firm_status: str
    membership_status: str
    role_id: uuid.UUID
    role_code: str
    role_name: str


class AuthService:
    """Orchestrates authentication, sessions, password lifecycle, and email verification."""

    def __init__(
        self,
        *,
        session_factory: sessionmaker[Session],
        settings: AppSettings,
        password_hasher: PasswordHasherService,
        rate_limiter: RateLimiter,
        email_provider: EmailNotificationProvider,
    ) -> None:
        self._session_factory = session_factory
        self._settings = settings
        self._hasher = password_hasher
        self._rate_limiter = rate_limiter
        self._email_provider = email_provider

    def _ip_digest(self, client_ip: str | None) -> str | None:
        salt = (
            self._settings.mfa_encryption_key.get_secret_value()
            if self._settings.mfa_encryption_key is not None
            else "clientvault-dev-ip-salt"
        )
        return hash_ip(client_ip, salt=salt)

    def _compute_expirations(
        self, *, remember_me: bool, mfa_pending: bool = False
    ) -> tuple[datetime, datetime]:
        now = datetime.now(timezone.utc)
        if mfa_pending:
            challenge_exp = now + timedelta(minutes=5)
            return challenge_exp, challenge_exp
        idle_exp = now + timedelta(minutes=self._settings.session_idle_timeout_minutes)
        abs_hours = (
            self._settings.session_remember_absolute_hours
            if remember_me
            else self._settings.session_absolute_timeout_hours
        )
        abs_exp = now + timedelta(hours=abs_hours)
        return min(idle_exp, abs_exp), abs_exp

    def _enforce_rate_limit(self, *, bucket: str, limit: int, window_seconds: int) -> None:
        decision = self._rate_limiter.check_and_consume(
            bucket=bucket, limit=limit, window_seconds=window_seconds
        )
        if not decision.allowed:
            raise RateLimitExceededError(
                "Too many authentication attempts; please retry later",
                retry_after_seconds=decision.retry_after_seconds,
            )

    def login(
        self,
        *,
        email: str,
        password: str,
        firm_identifier: str | None = None,
        remember_me: bool = False,
        client_ip: str | None = None,
        user_agent: str | None = None,
    ) -> LoginOutcome:
        normalized_email = UserRepository.normalize_email(email)
        ip_digest = self._ip_digest(client_ip)
        window = self._settings.auth_rate_limit_window_seconds

        self._enforce_rate_limit(
            bucket=f"login:ip:{ip_digest or 'unknown'}",
            limit=self._settings.login_max_attempts_per_ip,
            window_seconds=window,
        )
        self._enforce_rate_limit(
            bucket=f"login:acct:{hash_token(normalized_email)}",
            limit=self._settings.login_max_attempts_per_account,
            window_seconds=window,
        )

        now = datetime.now(timezone.utc)
        user_id: uuid.UUID | None = None
        user_email = normalized_email
        user_full_name = ""
        mfa_enabled = False
        auth_ok = False
        failure_event = "auth.login_failed"

        session = self._session_factory()
        try:
            with session.begin():
                user = UserRepository.get_by_email(session, normalized_email)
                if user is None:
                    # Burn equivalent Argon2id CPU to avoid user-enumeration timing leaks
                    self._hasher.verify_dummy(password)
                    AuditService.record_security_event(
                        session,
                        event_type="auth.login_unknown_account",
                        severity="low",
                        ip_hash=ip_digest,
                    )
                    auth_ok = False
                else:
                    user_id = user.id
                    user_email = user.email
                    user_full_name = user.full_name
                    mfa_enabled = user.mfa_enabled

                    # Check temporary lockout before verifying password
                    if user.locked_until is not None and user.locked_until > now:
                        self._hasher.verify_dummy(password)
                        AuditService.record_security_event(
                            session,
                            event_type="auth.login_blocked_locked",
                            severity="medium",
                            user_id=user.id,
                            ip_hash=ip_digest,
                        )
                        auth_ok = False
                    else:
                        pw_valid = self._hasher.verify_password(password, user.password_hash)
                        if not pw_valid:
                            user.failed_login_attempts += 1
                            if user.failed_login_attempts >= self._settings.login_max_attempts_per_account:
                                user.locked_until = now + timedelta(
                                    minutes=self._settings.account_lockout_minutes
                                )
                                failure_event = "auth.account_locked_bruteforce"
                            AuditService.record_security_event(
                                session,
                                event_type=failure_event,
                                severity="medium" if user.locked_until else "low",
                                user_id=user.id,
                                ip_hash=ip_digest,
                                details={"failed_attempts": user.failed_login_attempts},
                            )
                            auth_ok = False
                        elif (
                            user.status != "active"
                            or user.email_verified_at is None
                            or user.suspended_at is not None
                            or user.deactivated_at is not None
                        ):
                            AuditService.record_security_event(
                                session,
                                event_type="auth.login_inactive_or_unverified",
                                severity="low",
                                user_id=user.id,
                                ip_hash=ip_digest,
                                details={"status": user.status, "verified": user.email_verified_at is not None},
                            )
                            auth_ok = False
                        else:
                            auth_ok = True
                            user.failed_login_attempts = 0
                            user.locked_until = None
                            user.last_login_at = now
                            if self._hasher.needs_rehash(user.password_hash):
                                user.password_hash = self._hasher.hash_password(password)
        finally:
            session.close()

        if not auth_ok or user_id is None:
            raise AuthenticationError("Invalid credentials or account unavailable")

        # Resolve optional firm membership inside user_scoped_session under FORCE RLS
        selected_firm_id: uuid.UUID | None = None
        selected_firm_code: str | None = None
        selected_membership_id: uuid.UUID | None = None
        selected_role_code: str | None = None

        if firm_identifier is not None and firm_identifier.strip():
            target = firm_identifier.strip()
            target_uuid: uuid.UUID | None = None
            try:
                target_uuid = uuid.UUID(target)
            except ValueError:
                target_uuid = None

            with user_scoped_session(self._session_factory, user_id) as us:
                rows = RbacRepository.list_user_memberships_with_firms(us, user_id)
                for membership, firm, role in rows:
                    if membership.status != "active" or firm.status != "active":
                        continue
                    if (target_uuid is not None and firm.id == target_uuid) or (
                        firm.firm_code.lower() == target.lower()
                    ):
                        selected_firm_id = firm.id
                        selected_firm_code = firm.firm_code
                        selected_membership_id = membership.id
                        selected_role_code = role.code
                        break

            if selected_firm_id is None:
                err_session = self._session_factory()
                try:
                    with err_session.begin():
                        AuditService.record_security_event(
                            err_session,
                            event_type="auth.login_firm_denied",
                            severity="medium",
                            user_id=user_id,
                            ip_hash=ip_digest,
                        )
                finally:
                    err_session.close()
                raise AuthenticationError("Invalid credentials or account unavailable")

        raw_token = generate_opaque_token(32)
        raw_csrf = generate_opaque_token(32)
        idle_exp, abs_exp = self._compute_expirations(
            remember_me=remember_me, mfa_pending=mfa_enabled
        )

        sess_db = self._session_factory()
        try:
            with sess_db.begin():
                created = SessionRepository.create_session(
                    sess_db,
                    user_id=user_id,
                    token_hash=hash_token(raw_token),
                    csrf_token_hash=hash_token(raw_csrf),
                    active_firm_id=selected_firm_id,
                    active_membership_id=selected_membership_id,
                    mfa_verified=False,
                    mfa_pending=mfa_enabled,
                    ip_hash=ip_digest,
                    user_agent=user_agent,
                    remember_me=remember_me,
                    idle_expires_at=idle_exp,
                    absolute_expires_at=abs_exp,
                )
                AuditService.record_security_event(
                    sess_db,
                    event_type="auth.login_mfa_challenge" if mfa_enabled else "auth.login_succeeded",
                    severity="info",
                    user_id=user_id,
                    firm_id=selected_firm_id,
                    ip_hash=ip_digest,
                )
                session_id = created.id
        finally:
            sess_db.close()

        if selected_firm_id is not None and not mfa_enabled:
            with tenant_session(self._session_factory, selected_firm_id) as ts:
                AuditService.record_firm_audit_event(
                    ts,
                    firm_id=selected_firm_id,
                    actor_user_id=user_id,
                    actor_membership_id=selected_membership_id,
                    actor_role=selected_role_code or "member",
                    action="auth.login",
                    entity_type="user_session",
                    entity_id=session_id,
                    new_state_ref={"mfa_verified": False},
                )

        return LoginOutcome(
            session_id=session_id,
            raw_session_token=raw_token,
            raw_csrf_token=raw_csrf,
            mfa_required=mfa_enabled,
            active_firm_id=selected_firm_id,
            active_firm_code=selected_firm_code,
            active_role_code=selected_role_code,
            user_id=user_id,
            email=user_email,
            full_name=user_full_name,
            remember_me=remember_me,
            expires_at=idle_exp,
        )

    def authenticate_session(
        self,
        *,
        raw_session_token: str | None,
        require_csrf: bool = False,
        provided_csrf_token: str | None = None,
        allow_mfa_pending: bool = False,
    ) -> AuthContext:
        """Validate opaque session cookie, expiry, CSRF, user status, and active membership."""
        if not raw_session_token:
            raise AuthenticationError("Authentication required")

        token_digest = hash_token(raw_session_token)
        now = datetime.now(timezone.utc)

        pending_error: Exception | None = None
        ctx_base: dict | None = None
        session = self._session_factory()
        try:
            with session.begin():
                us = SessionRepository.get_by_token_hash(session, token_digest)
                if us is None or us.revoked_at is not None:
                    pending_error = AuthenticationError("Invalid or revoked session")
                elif us.absolute_expires_at <= now or us.idle_expires_at <= now:
                    us.revoked_at = now
                    us.revocation_reason = "expired"
                    pending_error = AuthenticationError("Session has expired")
                else:
                    user = UserRepository.get_by_id(session, us.user_id)
                    if (
                        user is None
                        or user.status != "active"
                        or user.email_verified_at is None
                        or user.suspended_at is not None
                        or user.deactivated_at is not None
                    ):
                        us.revoked_at = now
                        us.revocation_reason = "account_inactive"
                        pending_error = AuthenticationError("Account is inactive")
                    elif require_csrf and (
                        not provided_csrf_token
                        or not constant_time_equals(
                            hash_token(provided_csrf_token), us.csrf_token_hash
                        )
                    ):
                        AuditService.record_security_event(
                            session,
                            event_type="auth.csrf_validation_failed",
                            severity="high",
                            user_id=user.id,
                            firm_id=us.active_firm_id,
                        )
                        pending_error = PolicyViolationError("Invalid or missing CSRF token")
                    elif us.mfa_pending and not allow_mfa_pending:
                        pending_error = AuthenticationError(
                            "Multi-factor authentication verification is required"
                        )
                    else:
                        # Slide idle expiration on valid active requests
                        if not us.mfa_pending:
                            new_idle = now + timedelta(
                                minutes=self._settings.session_idle_timeout_minutes
                            )
                            us.idle_expires_at = min(new_idle, us.absolute_expires_at)
                            us.last_seen_at = now

                        ctx_base = {
                            "session_id": us.id,
                            "user_id": user.id,
                            "email": user.email,
                            "full_name": user.full_name,
                            "user_status": user.status,
                            "email_verified": user.email_verified_at is not None,
                            "mfa_enabled": user.mfa_enabled,
                            "mfa_verified": us.mfa_verified,
                            "mfa_pending": us.mfa_pending,
                            "active_firm_id": us.active_firm_id,
                            "active_membership_id": us.active_membership_id,
                            "csrf_token_hash": us.csrf_token_hash,
                        }
        finally:
            session.close()

        if pending_error is not None:
            raise pending_error
        assert ctx_base is not None

        active_role_code: str | None = None
        permissions: frozenset[str] = frozenset()
        active_firm_id: uuid.UUID | None = ctx_base["active_firm_id"]
        active_membership_id: uuid.UUID | None = ctx_base["active_membership_id"]

        if active_firm_id is not None and not ctx_base["mfa_pending"]:
            with tenant_session(self._session_factory, active_firm_id) as ts:
                resolved = RbacRepository.get_membership_with_permissions(
                    ts, firm_id=active_firm_id, user_id=ctx_base["user_id"]
                )
                if resolved is None:
                    raise AuthenticationError("Firm membership is no longer available")
                membership, firm, role, perms = resolved
                if membership.status != "active" or firm.status != "active":
                    # Immediately revoke firm-bound session if membership was suspended/revoked
                    self._revoke_session_internal(
                        session_id=ctx_base["session_id"],
                        user_id=ctx_base["user_id"],
                        reason=f"membership_{membership.status}",
                    )
                    raise AuthenticationError("Firm membership is suspended or revoked")
                active_role_code = role.code
                permissions = perms
                active_membership_id = membership.id

        return AuthContext(
            session_id=ctx_base["session_id"],
            user_id=ctx_base["user_id"],
            email=ctx_base["email"],
            full_name=ctx_base["full_name"],
            user_status=ctx_base["user_status"],
            email_verified=ctx_base["email_verified"],
            mfa_enabled=ctx_base["mfa_enabled"],
            mfa_verified=ctx_base["mfa_verified"],
            mfa_pending=ctx_base["mfa_pending"],
            active_firm_id=active_firm_id,
            active_membership_id=active_membership_id,
            active_role_code=active_role_code,
            permissions=permissions,
            csrf_token_hash=ctx_base["csrf_token_hash"],
        )

    def _revoke_session_internal(
        self, *, session_id: uuid.UUID, user_id: uuid.UUID, reason: str
    ) -> bool:
        session = self._session_factory()
        try:
            with session.begin():
                return SessionRepository.revoke_session_by_id(
                    session, session_id=session_id, user_id=user_id, reason=reason
                )
        finally:
            session.close()

    def logout(self, ctx: AuthContext) -> None:
        self._revoke_session_internal(
            session_id=ctx.session_id, user_id=ctx.user_id, reason="user_logout"
        )
        if ctx.active_firm_id is not None:
            with tenant_session(self._session_factory, ctx.active_firm_id) as ts:
                AuditService.record_firm_audit_event(
                    ts,
                    firm_id=ctx.active_firm_id,
                    actor_user_id=ctx.user_id,
                    actor_membership_id=ctx.active_membership_id,
                    actor_role=ctx.active_role_code or "member",
                    action="auth.logout",
                    entity_type="user_session",
                    entity_id=ctx.session_id,
                )

    def list_memberships(self, ctx: AuthContext) -> list[FirmMembershipSummary]:
        with user_scoped_session(self._session_factory, ctx.user_id) as us:
            rows = RbacRepository.list_user_memberships_with_firms(us, ctx.user_id)
            return [
                FirmMembershipSummary(
                    membership_id=m.id,
                    firm_id=f.id,
                    firm_code=f.firm_code,
                    firm_legal_name=f.legal_name,
                    firm_status=f.status,
                    membership_status=m.status,
                    role_id=r.id,
                    role_code=r.code,
                    role_name=r.name,
                )
                for m, f, r in rows
            ]

    def select_firm_context(
        self, ctx: AuthContext, *, firm_id: uuid.UUID
    ) -> LoginOutcome:
        """Bind active firm context and rotate session identifier to prevent fixation."""
        with user_scoped_session(self._session_factory, ctx.user_id) as us:
            rows = RbacRepository.list_user_memberships_with_firms(us, ctx.user_id)
            matched = next(
                (
                    (m, f, r)
                    for m, f, r in rows
                    if f.id == firm_id and m.status == "active" and f.status == "active"
                ),
                None,
            )
        if matched is None:
            raise PolicyViolationError("Active membership in requested firm is required")

        membership, firm, role = matched
        raw_token = generate_opaque_token(32)
        raw_csrf = generate_opaque_token(32)

        session = self._session_factory()
        try:
            with session.begin():
                us_row = SessionRepository.get_by_id_for_user(
                    session, session_id=ctx.session_id, user_id=ctx.user_id
                )
                if us_row is None or us_row.revoked_at is not None:
                    raise AuthenticationError("Session is no longer active")
                idle_exp, _ = self._compute_expirations(remember_me=us_row.remember_me)
                idle_exp = min(idle_exp, us_row.absolute_expires_at)
                SessionRepository.rotate_session_tokens(
                    session,
                    us_row,
                    new_token_hash=hash_token(raw_token),
                    new_csrf_hash=hash_token(raw_csrf),
                    idle_expires_at=idle_exp,
                    active_firm_id=firm.id,
                    active_membership_id=membership.id,
                    update_firm_context=True,
                )
                remember = us_row.remember_me
        finally:
            session.close()

        with tenant_session(self._session_factory, firm.id) as ts:
            AuditService.record_firm_audit_event(
                ts,
                firm_id=firm.id,
                actor_user_id=ctx.user_id,
                actor_membership_id=membership.id,
                actor_role=role.code,
                action="auth.firm_context_selected",
                entity_type="user_session",
                entity_id=ctx.session_id,
                new_state_ref={"firm_code": firm.firm_code},
            )

        return LoginOutcome(
            session_id=ctx.session_id,
            raw_session_token=raw_token,
            raw_csrf_token=raw_csrf,
            mfa_required=False,
            active_firm_id=firm.id,
            active_firm_code=firm.firm_code,
            active_role_code=role.code,
            user_id=ctx.user_id,
            email=ctx.email,
            full_name=ctx.full_name,
            remember_me=remember,
            expires_at=idle_exp,
        )

    def list_sessions(self, ctx: AuthContext) -> list[dict]:
        session = self._session_factory()
        try:
            with session.begin():
                rows = SessionRepository.list_user_sessions(session, ctx.user_id)
                return [
                    {
                        "session_id": r.id,
                        "active_firm_id": r.active_firm_id,
                        "mfa_verified": r.mfa_verified,
                        "is_current": r.id == ctx.session_id,
                        "user_agent": r.user_agent,
                        "last_seen_at": r.last_seen_at,
                        "idle_expires_at": r.idle_expires_at,
                        "absolute_expires_at": r.absolute_expires_at,
                        "created_at": r.created_at,
                    }
                    for r in rows
                ]
        finally:
            session.close()

    def revoke_session(self, ctx: AuthContext, *, target_session_id: uuid.UUID) -> bool:
        revoked = self._revoke_session_internal(
            session_id=target_session_id,
            user_id=ctx.user_id,
            reason="user_revoked_session",
        )
        if revoked and ctx.active_firm_id is not None:
            with tenant_session(self._session_factory, ctx.active_firm_id) as ts:
                AuditService.record_firm_audit_event(
                    ts,
                    firm_id=ctx.active_firm_id,
                    actor_user_id=ctx.user_id,
                    actor_membership_id=ctx.active_membership_id,
                    actor_role=ctx.active_role_code or "member",
                    action="auth.session_revoked",
                    entity_type="user_session",
                    entity_id=target_session_id,
                )
        return revoked

    def change_password(
        self,
        ctx: AuthContext,
        *,
        current_password: str,
        new_password: str,
    ) -> LoginOutcome:
        """Verify current password, update Argon2id hash, revoke other sessions, rotate current."""
        new_hash = self._hasher.hash_password(new_password)
        raw_token = generate_opaque_token(32)
        raw_csrf = generate_opaque_token(32)
        now = datetime.now(timezone.utc)

        session = self._session_factory()
        try:
            with session.begin():
                user = UserRepository.get_by_id(session, ctx.user_id)
                if user is None or not self._hasher.verify_password(
                    current_password, user.password_hash
                ):
                    AuditService.record_security_event(
                        session,
                        event_type="auth.password_change_failed",
                        severity="medium",
                        user_id=ctx.user_id,
                        firm_id=ctx.active_firm_id,
                    )
                    raise AuthenticationError("Current password is incorrect")

                user.password_hash = new_hash
                user.password_algo = "argon2id"
                user.password_changed_at = now

                SessionRepository.revoke_all_user_sessions(
                    session,
                    user_id=ctx.user_id,
                    reason="password_changed",
                    except_session_id=ctx.session_id,
                )
                us_row = SessionRepository.get_by_id_for_user(
                    session, session_id=ctx.session_id, user_id=ctx.user_id
                )
                if us_row is None:
                    raise AuthenticationError("Session not found")
                idle_exp, abs_exp = self._compute_expirations(remember_me=us_row.remember_me)
                SessionRepository.rotate_session_tokens(
                    session,
                    us_row,
                    new_token_hash=hash_token(raw_token),
                    new_csrf_hash=hash_token(raw_csrf),
                    idle_expires_at=idle_exp,
                    absolute_expires_at=abs_exp,
                )
                remember = us_row.remember_me
                AuditService.record_security_event(
                    session,
                    event_type="auth.password_changed",
                    severity="info",
                    user_id=ctx.user_id,
                    firm_id=ctx.active_firm_id,
                )
        finally:
            session.close()

        if ctx.active_firm_id is not None:
            with tenant_session(self._session_factory, ctx.active_firm_id) as ts:
                AuditService.record_firm_audit_event(
                    ts,
                    firm_id=ctx.active_firm_id,
                    actor_user_id=ctx.user_id,
                    actor_membership_id=ctx.active_membership_id,
                    actor_role=ctx.active_role_code or "member",
                    action="auth.password_changed",
                    entity_type="user",
                    entity_id=ctx.user_id,
                )

        return LoginOutcome(
            session_id=ctx.session_id,
            raw_session_token=raw_token,
            raw_csrf_token=raw_csrf,
            mfa_required=False,
            active_firm_id=ctx.active_firm_id,
            active_firm_code=None,
            active_role_code=ctx.active_role_code,
            user_id=ctx.user_id,
            email=ctx.email,
            full_name=ctx.full_name,
            remember_me=remember,
            expires_at=idle_exp,
        )

    def request_password_reset(self, *, email: str, client_ip: str | None = None) -> None:
        """Enumeration-resistant password reset initiation."""
        normalized_email = UserRepository.normalize_email(email)
        ip_digest = self._ip_digest(client_ip)
        window = self._settings.auth_rate_limit_window_seconds
        self._enforce_rate_limit(
            bucket=f"pwreset:ip:{ip_digest or 'unknown'}",
            limit=self._settings.reset_max_attempts_per_window,
            window_seconds=window,
        )
        self._enforce_rate_limit(
            bucket=f"pwreset:acct:{hash_token(normalized_email)}",
            limit=self._settings.reset_max_attempts_per_window,
            window_seconds=window,
        )

        raw_token: str | None = None
        target_email: str | None = None
        session = self._session_factory()
        try:
            with session.begin():
                user = UserRepository.get_by_email(session, normalized_email)
                if user is not None and user.status in ("active", "locked") and user.deactivated_at is None:
                    AuthTokenRepository.invalidate_pending(
                        session, user_id=user.id, purpose="password_reset"
                    )
                    raw_token = generate_opaque_token(32)
                    expires_at = datetime.now(timezone.utc) + timedelta(
                        minutes=self._settings.password_reset_ttl_minutes
                    )
                    AuthTokenRepository.create_token(
                        session,
                        user_id=user.id,
                        purpose="password_reset",
                        token_hash=hash_token(raw_token),
                        expires_at=expires_at,
                    )
                    target_email = user.email
                    AuditService.record_security_event(
                        session,
                        event_type="auth.password_reset_requested",
                        severity="info",
                        user_id=user.id,
                        ip_hash=ip_digest,
                    )
                else:
                    AuditService.record_security_event(
                        session,
                        event_type="auth.password_reset_ignored",
                        severity="low",
                        ip_hash=ip_digest,
                    )
        finally:
            session.close()

        if raw_token is not None and target_email is not None:
            self._email_provider.send(
                EmailDispatchRecord(
                    recipient_email=target_email,
                    template_name="password_reset",
                    subject="Reset your ClientVault password",
                    action_token=raw_token,
                )
            )

    def complete_password_reset(self, *, token: str, new_password: str) -> None:
        """Consume single-use reset token, update Argon2id hash, and invalidate all sessions."""
        new_hash = self._hasher.hash_password(new_password)
        token_digest = hash_token(token.strip())
        now = datetime.now(timezone.utc)

        user_id: uuid.UUID | None = None
        session = self._session_factory()
        try:
            with session.begin():
                consumed = AuthTokenRepository.consume_token(
                    session, purpose="password_reset", token_hash=token_digest
                )
                if consumed is None:
                    AuditService.record_security_event(
                        session,
                        event_type="auth.password_reset_invalid_token",
                        severity="medium",
                    )
                    raise ValidationError("Password reset token is invalid or expired")

                user = UserRepository.get_by_id(session, consumed.user_id)
                if user is None or user.deactivated_at is not None or user.status == "disabled":
                    raise AuthenticationError("Account is unavailable")

                user.password_hash = new_hash
                user.password_algo = "argon2id"
                user.password_changed_at = now
                user.failed_login_attempts = 0
                user.locked_until = None
                if user.status == "locked":
                    user.status = "active"

                revoked_count = SessionRepository.revoke_all_user_sessions(
                    session, user_id=user.id, reason="password_reset"
                )
                user_id = user.id
                AuditService.record_security_event(
                    session,
                    event_type="auth.password_reset_completed",
                    severity="info",
                    user_id=user.id,
                    details={"sessions_revoked": revoked_count},
                )
        finally:
            session.close()

        if user_id is not None:
            with user_scoped_session(self._session_factory, user_id) as us:
                rows = RbacRepository.list_user_memberships_with_firms(us, user_id)
                firm_roles = [(m.firm_id, m.id, r.code) for m, f, r in rows if m.status == "active"]
            for firm_id, membership_id, role_code in firm_roles:
                with tenant_session(self._session_factory, firm_id) as ts:
                    AuditService.record_firm_audit_event(
                        ts,
                        firm_id=firm_id,
                        actor_user_id=user_id,
                        actor_membership_id=membership_id,
                        actor_role=role_code,
                        action="auth.password_reset_completed",
                        entity_type="user",
                        entity_id=user_id,
                    )

    def issue_email_verification(self, *, user_id: uuid.UUID, email: str) -> str:
        """Issue and dispatch a single-use email verification token."""
        raw_token = generate_opaque_token(32)
        expires_at = datetime.now(timezone.utc) + timedelta(
            minutes=self._settings.email_verification_ttl_minutes
        )
        session = self._session_factory()
        try:
            with session.begin():
                AuthTokenRepository.invalidate_pending(
                    session, user_id=user_id, purpose="email_verification"
                )
                AuthTokenRepository.create_token(
                    session,
                    user_id=user_id,
                    purpose="email_verification",
                    token_hash=hash_token(raw_token),
                    expires_at=expires_at,
                )
        finally:
            session.close()

        self._email_provider.send(
            EmailDispatchRecord(
                recipient_email=email,
                template_name="email_verification",
                subject="Verify your ClientVault email address",
                action_token=raw_token,
            )
        )
        return raw_token

    def verify_email(self, *, token: str) -> None:
        """Consume single-use email verification token and activate user account."""
        token_digest = hash_token(token.strip())
        now = datetime.now(timezone.utc)
        session = self._session_factory()
        try:
            with session.begin():
                consumed = AuthTokenRepository.consume_token(
                    session, purpose="email_verification", token_hash=token_digest
                )
                if consumed is None:
                    raise ValidationError("Verification token is invalid or expired")
                user = UserRepository.get_by_id(session, consumed.user_id)
                if user is None or user.deactivated_at is not None or user.status == "disabled":
                    raise AuthenticationError("Account is unavailable")
                user.email_verified_at = now
                if user.status == "pending_verification":
                    user.status = "active"
                AuditService.record_security_event(
                    session,
                    event_type="auth.email_verified",
                    severity="info",
                    user_id=user.id,
                )
        finally:
            session.close()
