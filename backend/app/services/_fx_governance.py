"""Shared tenant ABAC, advisory-lock, and Decimal rounding helpers for MC-02B accounting services."""

from __future__ import annotations

import hashlib
import uuid
from decimal import Decimal, ROUND_HALF_EVEN, ROUND_HALF_UP

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.config import AppSettings
from app.core.exceptions import AuthorizationError, TenantContextError
from app.db.models.governance import SystemConfiguration
from app.db.models.rag import ClientAccessGrant
from app.repositories.rag import ClientAccessGrantRepository
from app.services.auth_service import AuthContext

_ABAC_STRICT_KEY = "rag.abac_strict"
_CLIENT_ABAC_EXEMPT_ROLES = frozenset({"firm_admin", "partner_approver"})


def require_firm_context(ctx: AuthContext) -> tuple[uuid.UUID, uuid.UUID]:
    if ctx.active_firm_id is None or ctx.active_membership_id is None:
        raise TenantContextError("Active firm context and membership are required")
    return ctx.active_firm_id, ctx.active_membership_id


def should_enforce_client_abac(
    session: Session,
    ctx: AuthContext,
    firm_id: uuid.UUID,
    settings: AppSettings | None = None,
) -> bool:
    role = (ctx.active_role_code or "").strip()
    if role in _CLIENT_ABAC_EXEMPT_ROLES:
        return False
    membership_id = ctx.active_membership_id
    if membership_id is None:
        raise AuthorizationError("Membership context is required")
    if settings is not None and settings.rag_abac_strict_client_grants:
        return True
    cfg = session.execute(
        select(SystemConfiguration).where(
            SystemConfiguration.firm_id == firm_id,
            SystemConfiguration.config_key == _ABAC_STRICT_KEY,
        )
    ).scalar_one_or_none()
    if cfg is not None and isinstance(cfg.config_value, dict) and bool(
        cfg.config_value.get("strict")
    ):
        return True
    return ClientAccessGrantRepository(session, firm_id).has_grants_for_membership(
        membership_id
    )


def assert_client_abac(
    session: Session,
    ctx: AuthContext,
    firm_id: uuid.UUID,
    client_id: uuid.UUID,
    *,
    settings: AppSettings | None = None,
    require_write: bool = False,
) -> None:
    if not should_enforce_client_abac(session, ctx, firm_id, settings=settings):
        return
    membership_id = ctx.active_membership_id
    assert membership_id is not None
    grant = session.execute(
        select(ClientAccessGrant).where(
            ClientAccessGrant.firm_id == firm_id,
            ClientAccessGrant.membership_id == membership_id,
            ClientAccessGrant.client_id == client_id,
        )
    ).scalar_one_or_none()
    if grant is None:
        raise AuthorizationError(
            "Cross-client access denied: membership lacks an active client grant"
        )
    if require_write and grant.access_level == "read":
        raise AuthorizationError(
            "Client grant allows read-only access; write operation denied"
        )


def client_grant_exists_clause(
    *, firm_id: uuid.UUID, actor_membership_id: uuid.UUID, client_id_col
):
    return (
        select(ClientAccessGrant.id)
        .where(
            ClientAccessGrant.firm_id == firm_id,
            ClientAccessGrant.membership_id == actor_membership_id,
            ClientAccessGrant.client_id == client_id_col,
        )
        .exists()
    )


def acquire_advisory_lock(session: Session, key: str) -> None:
    bind = session.get_bind()
    if bind is not None and bind.dialect.name == "postgresql":
        digest = hashlib.sha256(key.encode("utf-8")).digest()
        lock_key = int.from_bytes(digest[:8], byteorder="big", signed=True)
        session.execute(
            text("SELECT pg_advisory_xact_lock(CAST(:lock_key AS bigint))"),
            {"lock_key": lock_key},
        )


def rounding_mode_from_policy(policy_name: str | None) -> str:
    if policy_name == "ROUND_HALF_EVEN":
        return ROUND_HALF_EVEN
    return ROUND_HALF_UP


def decimal_zero() -> Decimal:
    return Decimal("0.0000")
