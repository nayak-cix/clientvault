"""Tenant-scoped AccountingPeriod repository (Domain B)."""

from __future__ import annotations

import uuid
from datetime import date

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.exceptions import ValidationError
from app.db.models.accounting import AccountingPeriod
from app.db.models.governance import SystemConfiguration
from app.db.models.rag import ClientAccessGrant
from app.repositories.base import TenantScopedRepository

_PERIOD_SORT_COLUMNS = {
    "created_at": AccountingPeriod.created_at,
    "start_date": AccountingPeriod.start_date,
    "end_date": AccountingPeriod.end_date,
    "period_code": AccountingPeriod.period_code,
    "close_status": AccountingPeriod.close_status,
}


class PeriodRepository(TenantScopedRepository[AccountingPeriod]):
    model = AccountingPeriod

    def get_by_id(
        self, period_id: uuid.UUID, *, for_update: bool = False
    ) -> AccountingPeriod | None:
        stmt = select(AccountingPeriod).where(
            AccountingPeriod.firm_id == self.firm_id,
            AccountingPeriod.id == period_id,
        )
        if for_update:
            stmt = stmt.with_for_update()
        return self.session.execute(stmt).scalar_one_or_none()

    def allow_overlapping_periods(self) -> bool:
        """Read firm accounting configuration (default False = overlaps prohibited)."""
        cfg = self.session.execute(
            select(SystemConfiguration.config_value).where(
                SystemConfiguration.firm_id == self.firm_id,
                SystemConfiguration.config_key == "accounting.allow_overlapping_periods",
            )
        ).scalar_one_or_none()
        if isinstance(cfg, dict) and isinstance(cfg.get("allow"), bool):
            return bool(cfg["allow"])
        return False

    def find_overlapping(
        self, *, client_id: uuid.UUID, start_date: date, end_date: date
    ) -> AccountingPeriod | None:
        return self.session.execute(
            select(AccountingPeriod).where(
                AccountingPeriod.firm_id == self.firm_id,
                AccountingPeriod.client_id == client_id,
                AccountingPeriod.start_date <= end_date,
                AccountingPeriod.end_date >= start_date,
            )
        ).scalars().first()

    def create(
        self,
        *,
        client_id: uuid.UUID,
        period_code: str,
        period_name: str,
        start_date: date,
        end_date: date,
    ) -> AccountingPeriod:
        period = AccountingPeriod(
            firm_id=self.firm_id,
            client_id=client_id,
            period_code=period_code.strip(),
            period_name=period_name.strip(),
            start_date=start_date,
            end_date=end_date,
            close_status="open",
        )
        self.session.add(period)
        self.session.flush()
        return period

    def list_paginated(
        self,
        *,
        offset: int,
        limit: int,
        client_id: uuid.UUID | None = None,
        close_status: str | None = None,
        sort_by: str = "start_date",
        sort_order: str = "desc",
        enforce_client_grants: bool = False,
        actor_membership_id: uuid.UUID | None = None,
    ) -> tuple[list[AccountingPeriod], int]:
        if sort_by not in _PERIOD_SORT_COLUMNS:
            raise ValidationError(f"Unsupported sort_by field '{sort_by}'")
        sort_col = _PERIOD_SORT_COLUMNS[sort_by]
        order_expr = sort_col.asc() if sort_order == "asc" else sort_col.desc()

        base = select(AccountingPeriod).where(AccountingPeriod.firm_id == self.firm_id)
        if client_id is not None:
            base = base.where(AccountingPeriod.client_id == client_id)
        if close_status is not None:
            base = base.where(AccountingPeriod.close_status == close_status)
        if enforce_client_grants:
            if actor_membership_id is None:
                return [], 0
            base = base.where(
                select(ClientAccessGrant.id)
                .where(
                    ClientAccessGrant.firm_id == self.firm_id,
                    ClientAccessGrant.membership_id == actor_membership_id,
                    ClientAccessGrant.client_id == AccountingPeriod.client_id,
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
