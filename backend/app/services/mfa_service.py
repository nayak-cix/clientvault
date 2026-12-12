"""Multi-factor authentication (TOTP + recovery codes) orchestration service."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy.orm import Session, sessionmaker

from app.core.config import AppSettings
from app.core.exceptions import (
    AuthenticationError,
    ConflictError,
    PolicyViolationError,
    RateLimitExceededError,
    ValidationError,
)
from app.db.session import tenant_session
from app.repositories.iam import MfaRepository, SessionRepository, UserRepository
from app.security.audit import AuditService
from app.security.mfa import RecoveryCodeService, TotpService
from app.security.passwords import PasswordHasherService
from app.security.rate_limit import RateLimiter
from app.security.tokens import generate_opaque_token, hash_token
from app.services.auth_service import AuthContext, AuthService, LoginOutcome


@dataclass(frozen=True)
class MfaEnrollmentInit:
    """Returned once during TOTP setup before confirmation."""

    provisioning_uri: str
    shared_secret: str
    issuer: str


class MfaService:
    """Orchestrates TOTP enrollment, confirmation, verification, recovery codes, and disablement."""

    def __init__(
        self,
        *,
        session_factory: sessionmaker[Session],
        settings: AppSettings,
        totp_service: TotpService,
        password_hasher: PasswordHasherService,
        rate_limiter: RateLimiter,
        auth_service: AuthService,
    ) -> None:
        self._session_factory = session_factory
        self._settings = settings
        self._totp = totp_service
        self._hasher = password_hasher
        self._rate_limiter = rate_limiter
        self._auth_service = auth_service

    def _enforce_mfa_rate_limit(
        self,
        user_id: uuid.UUID,
        *,
        scope: str = "verify",
        limit: int | None = None,
    ) -> None:
        window = self._settings.auth_rate_limit_window_seconds
        scoped_limit = (
            limit if limit is not None else self._settings.mfa_max_attempts_per_window
        )
        scoped_decision = self._rate_limiter.check_and_consume(
            bucket=f"mfa:{scope}:{user_id}",
            limit=scoped_limit,
            window_seconds=window,
        )
        if not scoped_decision.allowed:
            raise RateLimitExceededError(
                "Too many MFA attempts; please retry later",
                retry_after_seconds=scoped_decision.retry_after_seconds,
            )

        agg_decision = self._rate_limiter.check_and_consume(
            bucket=f"mfa:aggregate:{user_id}",
            limit=self._settings.effective_mfa_aggregate_limit(),
            window_seconds=window,
        )
        if not agg_decision.allowed:
            raise RateLimitExceededError(
                "Too many MFA attempts across MFA operations; please retry later",
                retry_after_seconds=agg_decision.retry_after_seconds,
            )

    def begin_enrollment(self, ctx: AuthContext) -> MfaEnrollmentInit:
        """Generate encrypted pending TOTP secret; MFA remains inactive until confirmed."""
        self._enforce_mfa_rate_limit(
            ctx.user_id,
            scope="enroll_init",
            limit=self._settings.mfa_enroll_init_max_attempts_per_window,
        )
        secret = self._totp.generate_secret()
        encrypted = self._totp.encrypt_secret(secret, user_id=str(ctx.user_id))
        uri = self._totp.provisioning_uri(secret=secret, account_email=ctx.email)

        session = self._session_factory()
        try:
            with session.begin():
                MfaRepository.upsert_pending_totp(
                    session,
                    user_id=ctx.user_id,
                    encrypted_secret=encrypted,
                    encryption_key_id=self._settings.encryption_key_id,
                )
                AuditService.record_security_event(
                    session,
                    event_type="mfa.enrollment_initiated",
                    severity="info",
                    user_id=ctx.user_id,
                    firm_id=ctx.active_firm_id,
                )
        finally:
            session.close()

        return MfaEnrollmentInit(
            provisioning_uri=uri,
            shared_secret=secret,
            issuer=self._settings.mfa_issuer_name,
        )

    def confirm_enrollment(self, ctx: AuthContext, *, code: str) -> list[str]:
        """Verify first TOTP code, activate MFA, and return single-use recovery codes once."""
        self._enforce_mfa_rate_limit(ctx.user_id, scope="enroll")
        now = datetime.now(timezone.utc)
        recovery_codes = RecoveryCodeService.generate_codes()
        code_hashes = [RecoveryCodeService.hash_code(c) for c in recovery_codes]

        session = self._session_factory()
        try:
            with session.begin():
                cfg = MfaRepository.get_by_user_id(session, ctx.user_id)
                if cfg is None or cfg.disabled_at is not None or not cfg.is_pending:
                    raise ValidationError("No pending MFA enrollment found")

                secret = self._totp.decrypt_secret(
                    cfg.encrypted_secret, user_id=str(ctx.user_id)
                )
                ok, step = self._totp.verify_code(
                    secret=secret, code=code, last_verified_step=cfg.last_verified_step
                )
                if not ok:
                    AuditService.record_security_event(
                        session,
                        event_type="mfa.enrollment_confirm_failed",
                        severity="medium",
                        user_id=ctx.user_id,
                        firm_id=ctx.active_firm_id,
                    )
                    raise ValidationError("Invalid TOTP verification code")

                cfg.is_pending = False
                cfg.enabled_at = now
                cfg.last_verified_step = step

                user = UserRepository.get_by_id(session, ctx.user_id)
                if user is None:
                    raise AuthenticationError("Account unavailable")
                user.mfa_enabled = True

                MfaRepository.replace_recovery_codes(
                    session, user_id=ctx.user_id, code_hashes=code_hashes
                )
                us = SessionRepository.get_by_id_for_user(
                    session, session_id=ctx.session_id, user_id=ctx.user_id
                )
                if us is not None:
                    us.mfa_verified = True
                    us.mfa_pending = False

                AuditService.record_security_event(
                    session,
                    event_type="mfa.enrolled",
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
                    action="mfa.enrolled",
                    entity_type="user",
                    entity_id=ctx.user_id,
                )

        return recovery_codes

    def verify_challenge(self, ctx: AuthContext, *, code: str) -> LoginOutcome:
        """Complete TOTP MFA challenge and rotate session identifier."""
        self._enforce_mfa_rate_limit(ctx.user_id)
        raw_token = generate_opaque_token(32)
        raw_csrf = generate_opaque_token(32)

        session = self._session_factory()
        try:
            with session.begin():
                cfg = MfaRepository.get_by_user_id(session, ctx.user_id)
                if cfg is None or cfg.is_pending or cfg.disabled_at is not None:
                    raise ValidationError("MFA is not active for this account")

                secret = self._totp.decrypt_secret(
                    cfg.encrypted_secret, user_id=str(ctx.user_id)
                )
                ok, step = self._totp.verify_code(
                    secret=secret, code=code, last_verified_step=cfg.last_verified_step
                )
                if not ok:
                    AuditService.record_security_event(
                        session,
                        event_type="mfa.verify_failed",
                        severity="medium",
                        user_id=ctx.user_id,
                        firm_id=ctx.active_firm_id,
                    )
                    raise AuthenticationError("Invalid MFA verification code")

                cfg.last_verified_step = step
                us = SessionRepository.get_by_id_for_user(
                    session, session_id=ctx.session_id, user_id=ctx.user_id
                )
                if us is None or us.revoked_at is not None:
                    raise AuthenticationError("Session unavailable")
                idle_exp, abs_exp = self._auth_service._compute_expirations(
                    remember_me=us.remember_me, mfa_pending=False
                )
                SessionRepository.rotate_session_tokens(
                    session,
                    us,
                    new_token_hash=hash_token(raw_token),
                    new_csrf_hash=hash_token(raw_csrf),
                    idle_expires_at=idle_exp,
                    absolute_expires_at=abs_exp,
                    mfa_verified=True,
                    mfa_pending=False,
                )
                remember = us.remember_me
                active_firm_id = us.active_firm_id
                AuditService.record_security_event(
                    session,
                    event_type="mfa.verified",
                    severity="info",
                    user_id=ctx.user_id,
                    firm_id=active_firm_id,
                )
        finally:
            session.close()

        if active_firm_id is not None:
            with tenant_session(self._session_factory, active_firm_id) as ts:
                AuditService.record_firm_audit_event(
                    ts,
                    firm_id=active_firm_id,
                    actor_user_id=ctx.user_id,
                    actor_membership_id=ctx.active_membership_id,
                    actor_role=ctx.active_role_code or "member",
                    action="mfa.verified",
                    entity_type="user",
                    entity_id=ctx.user_id,
                )

        return LoginOutcome(
            session_id=ctx.session_id,
            raw_session_token=raw_token,
            raw_csrf_token=raw_csrf,
            mfa_required=False,
            active_firm_id=active_firm_id,
            active_firm_code=None,
            active_role_code=ctx.active_role_code,
            user_id=ctx.user_id,
            email=ctx.email,
            full_name=ctx.full_name,
            remember_me=remember,
            expires_at=idle_exp,
        )

    def recover_with_code(self, ctx: AuthContext, *, recovery_code: str) -> LoginOutcome:
        """Verify and consume a single-use recovery code, then rotate session."""
        self._enforce_mfa_rate_limit(ctx.user_id)
        code_digest = RecoveryCodeService.hash_code(recovery_code)
        raw_token = generate_opaque_token(32)
        raw_csrf = generate_opaque_token(32)

        session = self._session_factory()
        try:
            with session.begin():
                if not ctx.mfa_enabled:
                    raise ValidationError("MFA is not enabled on this account")

                consumed = MfaRepository.consume_recovery_code(
                    session, user_id=ctx.user_id, code_hash=code_digest
                )
                if not consumed:
                    AuditService.record_security_event(
                        session,
                        event_type="mfa.recovery_failed",
                        severity="medium",
                        user_id=ctx.user_id,
                        firm_id=ctx.active_firm_id,
                    )
                    raise AuthenticationError("Invalid or already used recovery code")

                us = SessionRepository.get_by_id_for_user(
                    session, session_id=ctx.session_id, user_id=ctx.user_id
                )
                if us is None or us.revoked_at is not None:
                    raise AuthenticationError("Session unavailable")
                idle_exp, abs_exp = self._auth_service._compute_expirations(
                    remember_me=us.remember_me, mfa_pending=False
                )
                SessionRepository.rotate_session_tokens(
                    session,
                    us,
                    new_token_hash=hash_token(raw_token),
                    new_csrf_hash=hash_token(raw_csrf),
                    idle_expires_at=idle_exp,
                    absolute_expires_at=abs_exp,
                    mfa_verified=True,
                    mfa_pending=False,
                )
                remember = us.remember_me
                active_firm_id = us.active_firm_id
                AuditService.record_security_event(
                    session,
                    event_type="mfa.recovery_code_used",
                    severity="medium",
                    user_id=ctx.user_id,
                    firm_id=active_firm_id,
                )
        finally:
            session.close()

        if active_firm_id is not None:
            with tenant_session(self._session_factory, active_firm_id) as ts:
                AuditService.record_firm_audit_event(
                    ts,
                    firm_id=active_firm_id,
                    actor_user_id=ctx.user_id,
                    actor_membership_id=ctx.active_membership_id,
                    actor_role=ctx.active_role_code or "member",
                    action="mfa.recovery_code_used",
                    entity_type="user",
                    entity_id=ctx.user_id,
                )

        return LoginOutcome(
            session_id=ctx.session_id,
            raw_session_token=raw_token,
            raw_csrf_token=raw_csrf,
            mfa_required=False,
            active_firm_id=active_firm_id,
            active_firm_code=None,
            active_role_code=ctx.active_role_code,
            user_id=ctx.user_id,
            email=ctx.email,
            full_name=ctx.full_name,
            remember_me=remember,
            expires_at=idle_exp,
        )

    def disable_mfa(
        self,
        ctx: AuthContext,
        *,
        current_password: str,
        totp_code: str,
    ) -> None:
        """Disable MFA after verifying both password and current TOTP code."""
        self._enforce_mfa_rate_limit(ctx.user_id)
        now = datetime.now(timezone.utc)

        session = self._session_factory()
        try:
            with session.begin():
                user = UserRepository.get_by_id(session, ctx.user_id)
                if user is None or not self._hasher.verify_password(
                    current_password, user.password_hash
                ):
                    raise AuthenticationError("Invalid credentials")

                cfg = MfaRepository.get_by_user_id(session, ctx.user_id)
                if cfg is None or cfg.is_pending or cfg.disabled_at is not None:
                    raise ConflictError("MFA is not currently active")

                secret = self._totp.decrypt_secret(
                    cfg.encrypted_secret, user_id=str(ctx.user_id)
                )
                ok, _ = self._totp.verify_code(
                    secret=secret, code=totp_code, last_verified_step=cfg.last_verified_step
                )
                if not ok:
                    raise AuthenticationError("Invalid TOTP verification code")

                cfg.disabled_at = now
                cfg.is_pending = True
                user.mfa_enabled = False
                MfaRepository.revoke_all_recovery_codes(session, ctx.user_id)
                AuditService.record_security_event(
                    session,
                    event_type="mfa.disabled",
                    severity="medium",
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
                    action="mfa.disabled",
                    entity_type="user",
                    entity_id=ctx.user_id,
                )

    def get_security_status(self, ctx: AuthContext) -> dict:
        session = self._session_factory()
        try:
            with session.begin():
                user = UserRepository.get_by_id(session, ctx.user_id)
                if user is None:
                    raise AuthenticationError("Account unavailable")
                unused_codes = MfaRepository.count_unused_recovery_codes(session, ctx.user_id)
                active_sessions = len(SessionRepository.list_user_sessions(session, ctx.user_id))
                return {
                    "user_id": user.id,
                    "email_verified": user.email_verified_at is not None,
                    "email_verified_at": user.email_verified_at,
                    "mfa_enabled": user.mfa_enabled,
                    "mfa_methods": ["totp"] if user.mfa_enabled else [],
                    "recovery_codes_remaining": unused_codes,
                    "password_changed_at": user.password_changed_at,
                    "active_sessions_count": active_sessions,
                    "webauthn_supported": False,
                }
        finally:
            session.close()
