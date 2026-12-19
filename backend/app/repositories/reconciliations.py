"""Tenant-scoped ReconciliationRun and ReconciliationMatch repository (Domain F)."""

from __future__ import annotations

import uuid
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.exceptions import ValidationError
from app.db.models.operations import ReconciliationMatch, ReconciliationRun
from app.db.models.rag import ClientAccessGrant
from app.repositories.base import TenantScopedRepository

_RECON_SORT_COLUMNS = {
    "created_at": ReconciliationRun.created_at,
    "run_status": ReconciliationRun.run_status,
    "net_variance_amount": ReconciliationRun.net_variance_amount,
}


class ReconciliationRepository(TenantScopedRepository[ReconciliationRun]):
    model = ReconciliationRun

    def get_run_by_id(
        self, run_id: uuid.UUID, *, for_update: bool = False
    ) -> ReconciliationRun | None:
        stmt = select(ReconciliationRun).where(
            ReconciliationRun.firm_id == self.firm_id,
            ReconciliationRun.id == run_id,
        )
        if for_update:
            stmt = stmt.with_for_update()
        return self.session.execute(stmt).scalar_one_or_none()

    def get_run_by_idempotency_key(self, idempotency_key: str) -> ReconciliationRun | None:
        return self.session.execute(
            select(ReconciliationRun).where(
                ReconciliationRun.firm_id == self.firm_id,
                ReconciliationRun.idempotency_key == idempotency_key,
            )
        ).scalar_one_or_none()

    def get_match_by_id(self, match_id: uuid.UUID) -> ReconciliationMatch | None:
        return self.session.execute(
            select(ReconciliationMatch).where(
                ReconciliationMatch.firm_id == self.firm_id,
                ReconciliationMatch.id == match_id,
            )
        ).scalar_one_or_none()

    def create_run(
        self,
        *,
        client_id: uuid.UUID,
        period_id: uuid.UUID,
        financial_account_id: uuid.UUID,
        idempotency_key: str,
        initiated_by_membership_id: uuid.UUID,
        currency: str,
        total_source_amount: Decimal,
        total_ledger_amount: Decimal,
    ) -> ReconciliationRun:
        run = ReconciliationRun(
            firm_id=self.firm_id,
            client_id=client_id,
            period_id=period_id,
            financial_account_id=financial_account_id,
            idempotency_key=idempotency_key.strip(),
            run_status="queued",
            initiated_by_membership_id=initiated_by_membership_id,
            total_source_amount=total_source_amount,
            total_ledger_amount=total_ledger_amount,
            net_variance_amount=total_source_amount - total_ledger_amount,
            currency=currency,
        )
        self.session.add(run)
        self.session.flush()
        return run

    def list_runs_paginated(
        self,
        *,
        offset: int,
        limit: int,
        client_id: uuid.UUID | None = None,
        period_id: uuid.UUID | None = None,
        run_status: str | None = None,
        sort_by: str = "created_at",
        sort_order: str = "desc",
        enforce_client_grants: bool = False,
        actor_membership_id: uuid.UUID | None = None,
    ) -> tuple[list[ReconciliationRun], int]:
        if sort_by not in _RECON_SORT_COLUMNS:
            raise ValidationError(f"Unsupported sort_by field '{sort_by}'")
        sort_col = _RECON_SORT_COLUMNS[sort_by]
        order_expr = sort_col.asc() if sort_order == "asc" else sort_col.desc()

        base = select(ReconciliationRun).where(ReconciliationRun.firm_id == self.firm_id)
        if client_id is not None:
            base = base.where(ReconciliationRun.client_id == client_id)
        if period_id is not None:
            base = base.where(ReconciliationRun.period_id == period_id)
        if run_status is not None:
            base = base.where(ReconciliationRun.run_status == run_status)
        if enforce_client_grants:
            if actor_membership_id is None:
                return [], 0
            base = base.where(
                select(ClientAccessGrant.id)
                .where(
                    ClientAccessGrant.firm_id == self.firm_id,
                    ClientAccessGrant.membership_id == actor_membership_id,
                    ClientAccessGrant.client_id == ReconciliationRun.client_id,
                )
                .exists()
            )

        total = int(
            self.session.execute(
                select(func.count()).select_from(base.subquery())
            ).scalar_one()
        )
        items = list(
            self.session.execute(base.order_by(order_expr).offset(offset).limit(limit))
            .scalars()
            .all()
        )
        return items, total

    def create_match(
        self,
        *,
        reconciliation_run_id: uuid.UUID,
        client_id: uuid.UUID,
        period_id: uuid.UUID,
        source_transaction_id: uuid.UUID | None,
        ledger_entry_id: uuid.UUID | None,
        match_status: str,
        matched_amount: Decimal,
        variance_amount: Decimal,
        currency: str,
        matching_rationale: str,
    ) -> ReconciliationMatch:
        match = ReconciliationMatch(
            firm_id=self.firm_id,
            reconciliation_run_id=reconciliation_run_id,
            client_id=client_id,
            period_id=period_id,
            source_transaction_id=source_transaction_id,
            ledger_entry_id=ledger_entry_id,
            match_status=match_status,
            matched_amount=matched_amount,
            variance_amount=variance_amount,
            currency=currency,
            matching_rationale=matching_rationale.strip(),
        )
        self.session.add(match)
        self.session.flush()
        return match

    def list_matches_for_run(
        self, run_id: uuid.UUID, *, match_status: str | None = None
    ) -> list[ReconciliationMatch]:
        stmt = select(ReconciliationMatch).where(
            ReconciliationMatch.firm_id == self.firm_id,
            ReconciliationMatch.reconciliation_run_id == run_id,
        )
        if match_status is not None:
            stmt = stmt.where(ReconciliationMatch.match_status == match_status)
        return list(
            self.session.execute(stmt.order_by(ReconciliationMatch.created_at.asc()))
            .scalars()
            .all()
        )
