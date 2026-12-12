"""Tenant-scoped Client repository (Domain A)."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.exceptions import ValidationError
from app.db.models.accounting import AccountingPeriod, Client, FinancialAccount, Transaction
from app.db.models.operations import ExceptionRecord
from app.repositories.base import TenantScopedRepository

_CLIENT_SORT_COLUMNS = {
    "created_at": Client.created_at,
    "updated_at": Client.updated_at,
    "client_code": Client.client_code,
    "legal_name": Client.legal_name,
    "status": Client.status,
}


class ClientRepository(TenantScopedRepository[Client]):
    model = Client

    def get_by_id(self, client_id: uuid.UUID, *, for_update: bool = False) -> Client | None:
        stmt = select(Client).where(Client.firm_id == self.firm_id, Client.id == client_id)
        if for_update:
            stmt = stmt.with_for_update()
        return self.session.execute(stmt).scalar_one_or_none()

    def create(
        self,
        *,
        client_code: str,
        legal_name: str,
        sector: str | None,
        registration_ref: str | None,
        functional_currency: str,
        status: str,
    ) -> Client:
        client = Client(
            firm_id=self.firm_id,
            client_code=client_code.strip(),
            legal_name=legal_name.strip(),
            sector=sector.strip() if sector else None,
            registration_ref=registration_ref.strip() if registration_ref else None,
            functional_currency=functional_currency,
            status=status,
        )
        self.session.add(client)
        self.session.flush()
        return client

    def list_paginated(
        self,
        *,
        offset: int,
        limit: int,
        status: str | None = None,
        search: str | None = None,
        sort_by: str = "created_at",
        sort_order: str = "desc",
    ) -> tuple[list[Client], int]:
        if sort_by not in _CLIENT_SORT_COLUMNS:
            raise ValidationError(f"Unsupported sort_by field '{sort_by}'")
        sort_col = _CLIENT_SORT_COLUMNS[sort_by]
        order_expr = sort_col.asc() if sort_order == "asc" else sort_col.desc()

        base = select(Client).where(Client.firm_id == self.firm_id)
        if status is not None:
            base = base.where(Client.status == status)
        if search:
            term = f"%{search.strip()}%"
            base = base.where(
                Client.legal_name.ilike(term) | Client.client_code.ilike(term)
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

    def get_operational_counts(self, client_id: uuid.UUID) -> dict[str, int | datetime | None]:
        active_periods = int(
            self.session.execute(
                select(func.count())
                .select_from(AccountingPeriod)
                .where(
                    AccountingPeriod.firm_id == self.firm_id,
                    AccountingPeriod.client_id == client_id,
                    AccountingPeriod.close_status != "closed",
                )
            ).scalar_one()
        )
        closed_periods = int(
            self.session.execute(
                select(func.count())
                .select_from(AccountingPeriod)
                .where(
                    AccountingPeriod.firm_id == self.firm_id,
                    AccountingPeriod.client_id == client_id,
                    AccountingPeriod.close_status == "closed",
                )
            ).scalar_one()
        )
        open_exceptions = int(
            self.session.execute(
                select(func.count())
                .select_from(ExceptionRecord)
                .where(
                    ExceptionRecord.firm_id == self.firm_id,
                    ExceptionRecord.client_id == client_id,
                    ExceptionRecord.status.notin_(("resolved", "dismissed")),
                )
            ).scalar_one()
        )
        tx_count = int(
            self.session.execute(
                select(func.count())
                .select_from(Transaction)
                .where(
                    Transaction.firm_id == self.firm_id,
                    Transaction.client_id == client_id,
                )
            ).scalar_one()
        )
        last_recon = self.session.execute(
            select(func.max(FinancialAccount.last_reconciled_at)).where(
                FinancialAccount.firm_id == self.firm_id,
                FinancialAccount.client_id == client_id,
            )
        ).scalar_one_or_none()
        return {
            "active_periods_count": active_periods,
            "closed_periods_count": closed_periods,
            "open_exceptions_count": open_exceptions,
            "transactions_count": tx_count,
            "last_reconciled_at": last_recon,
        }
