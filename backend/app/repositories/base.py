"""Base tenant-scoped and governance repositories using parameterized SQLAlchemy queries."""

from __future__ import annotations

import uuid
from typing import Generic, TypeVar

from sqlalchemy import Engine, func, select, text
from sqlalchemy.orm import Session

from app.core.exceptions import NotFoundError, PolicyViolationError, TenantContextError
from app.db.models.accounting import Transaction
from app.db.models.tenant import FirmMembership, Permission, Role

TModel = TypeVar("TModel")


class TenantScopedRepository(Generic[TModel]):
    """Base repository bound to an active tenant_session() and explicit firm_id."""

    model: type[TModel]

    def __init__(self, session: Session, firm_id: uuid.UUID) -> None:
        if not isinstance(firm_id, uuid.UUID):
            raise TenantContextError("firm_id must be a valid UUID")
        self.session = session
        self.firm_id = firm_id
        self._assert_session_firm_context()

    def _assert_session_firm_context(self) -> None:
        """Verify PostgreSQL transaction-local app.current_firm_id matches repository firm_id."""
        bound = self.session.execute(
            text("SELECT current_setting('app.current_firm_id', true)")
        ).scalar_one_or_none()
        if bound != str(self.firm_id):
            raise TenantContextError(
                "Database session is missing matching app.current_firm_id tenant context"
            )

    def count_all(self) -> int:
        """Count records visible to the active tenant under RLS."""
        stmt = select(func.count()).select_from(self.model).where(
            getattr(self.model, "firm_id") == self.firm_id
        )
        return int(self.session.execute(stmt).scalar_one())


class SystemCatalogRepository:
    """Read-only database probes and global RBAC catalog queries."""

    @staticmethod
    def ping_database(engine: Engine) -> bool:
        """Verify database pool connectivity using a minimal parameterized probe."""
        with engine.connect() as conn:
            result = conn.execute(text("SELECT 1")).scalar_one()
        return result == 1

    @staticmethod
    def list_system_roles(session: Session) -> list[Role]:
        """List read-only baseline system roles (firm_id IS NULL)."""
        stmt = select(Role).where(Role.firm_id.is_(None), Role.is_system.is_(True))
        return list(session.execute(stmt).scalars().all())

    @staticmethod
    def list_permissions(session: Session) -> list[Permission]:
        """List global atomic permissions catalog."""
        stmt = select(Permission).order_by(Permission.code.asc())
        return list(session.execute(stmt).scalars().all())


class MembershipGovernanceRepository:
    """Enforces Phase 1 handoff governance invariants in repository operations."""

    @staticmethod
    def verify_role_assignable(
        session: Session, *, firm_id: uuid.UUID, role_id: uuid.UUID
    ) -> Role:
        """Ensure assigned role is either a system role or belongs to the same firm.

        Addresses Phase 1 handoff observation #2 (firm_memberships.role_id -> roles.id
        is single-column to allow NULL firm_id on system roles).
        """
        role = session.execute(
            select(Role).where(Role.id == role_id)
        ).scalar_one_or_none()
        if role is None:
            raise NotFoundError("Requested role was not found")
        if role.firm_id is not None and role.firm_id != firm_id:
            raise PolicyViolationError(
                "Cross-tenant role assignment is prohibited"
            )
        return role

    @staticmethod
    def revoke_membership(
        session: Session, *, firm_id: uuid.UUID, membership_id: uuid.UUID
    ) -> FirmMembership:
        """Revoke membership status instead of hard-deleting referenced memberships.

        Addresses Phase 1 handoff observation #4 regarding composite ON DELETE SET NULL FKs.
        """
        membership = session.execute(
            select(FirmMembership).where(
                FirmMembership.firm_id == firm_id,
                FirmMembership.id == membership_id,
            )
        ).scalar_one_or_none()
        if membership is None:
            raise NotFoundError("Firm membership was not found")
        membership.status = "revoked"
        session.flush()
        return membership

    @staticmethod
    def assert_posted_transaction_scope_immutable(
        transaction: Transaction,
        *,
        target_client_id: uuid.UUID,
        target_period_id: uuid.UUID,
    ) -> None:
        """Prevent re-scoping client_id or period_id on posted/reconciled/reversed transactions.

        Addresses Phase 1 handoff observation #3 alongside DB immutability triggers.
        """
        if transaction.status in ("posted", "reconciled", "reversed") and (
            transaction.client_id != target_client_id
            or transaction.period_id != target_period_id
        ):
            raise PolicyViolationError(
                "client_id and period_id cannot be modified on posted transactions"
            )
