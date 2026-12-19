"""Tenant-scoped ChartOfAccount, FinancialAccount, and Transaction repositories (Domain C)."""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.exceptions import ValidationError
from app.db.models.accounting import (
    ChartOfAccount,
    FinancialAccount,
    LedgerEntry,
    Transaction,
)
from app.db.models.rag import ClientAccessGrant
from app.repositories.base import TenantScopedRepository

_TX_SORT_COLUMNS = {
    "created_at": Transaction.created_at,
    "transaction_date": Transaction.transaction_date,
    "amount": Transaction.amount,
    "status": Transaction.status,
}


class AccountingAccountRepository(TenantScopedRepository[ChartOfAccount]):
    model = ChartOfAccount

    def get_coa_by_id(
        self, coa_id: uuid.UUID, *, for_update: bool = False
    ) -> ChartOfAccount | None:
        stmt = select(ChartOfAccount).where(
            ChartOfAccount.firm_id == self.firm_id,
            ChartOfAccount.id == coa_id,
        )
        if for_update:
            stmt = stmt.with_for_update()
        return self.session.execute(stmt).scalar_one_or_none()

    def create_coa(
        self,
        *,
        client_id: uuid.UUID,
        account_code: str,
        account_name: str,
        account_type: str,
        normal_balance: str,
        currency: str,
        parent_account_id: uuid.UUID | None,
        monetary_classification: str = "unclassified",
        fx_revalue_enabled: bool = False,
        fx_treatment_role: str = "none",
        historical_rate_tracking: bool = False,
        is_net_investment_item: bool = False,
    ) -> ChartOfAccount:
        coa = ChartOfAccount(
            firm_id=self.firm_id,
            client_id=client_id,
            account_code=account_code.strip(),
            account_name=account_name.strip(),
            account_type=account_type,
            normal_balance=normal_balance,
            currency=currency,
            parent_account_id=parent_account_id,
            monetary_classification=monetary_classification,
            fx_revalue_enabled=fx_revalue_enabled,
            fx_treatment_role=fx_treatment_role,
            historical_rate_tracking=historical_rate_tracking,
            is_net_investment_item=is_net_investment_item,
        )
        self.session.add(coa)
        self.session.flush()
        return coa

    def get_financial_account_by_id(self, account_id: uuid.UUID) -> FinancialAccount | None:
        return self.session.execute(
            select(FinancialAccount).where(
                FinancialAccount.firm_id == self.firm_id,
                FinancialAccount.id == account_id,
            )
        ).scalar_one_or_none()

    def create_financial_account(
        self,
        *,
        client_id: uuid.UUID,
        gl_account_id: uuid.UUID,
        account_name: str,
        account_kind: str,
        institution_name: str | None,
        account_mask: str | None,
        currency: str,
    ) -> FinancialAccount:
        fa = FinancialAccount(
            firm_id=self.firm_id,
            client_id=client_id,
            gl_account_id=gl_account_id,
            account_name=account_name.strip(),
            account_kind=account_kind,
            institution_name=institution_name.strip() if institution_name else None,
            account_mask=account_mask.strip() if account_mask else None,
            currency=currency,
        )
        self.session.add(fa)
        self.session.flush()
        return fa


class TransactionRepository(TenantScopedRepository[Transaction]):
    model = Transaction

    def get_by_id(
        self, transaction_id: uuid.UUID, *, for_update: bool = False
    ) -> Transaction | None:
        stmt = select(Transaction).where(
            Transaction.firm_id == self.firm_id,
            Transaction.id == transaction_id,
        )
        if for_update:
            stmt = stmt.with_for_update()
        return self.session.execute(stmt).scalar_one_or_none()

    def get_by_idempotency_key(self, idempotency_key: str) -> Transaction | None:
        return self.session.execute(
            select(Transaction).where(
                Transaction.firm_id == self.firm_id,
                Transaction.idempotency_key == idempotency_key,
            )
        ).scalar_one_or_none()

    def get_by_external_ref(
        self, *, financial_account_id: uuid.UUID, external_transaction_ref: str
    ) -> Transaction | None:
        return self.session.execute(
            select(Transaction).where(
                Transaction.firm_id == self.firm_id,
                Transaction.financial_account_id == financial_account_id,
                Transaction.external_transaction_ref == external_transaction_ref,
            )
        ).scalar_one_or_none()

    def get_ledger_entry_by_id(self, ledger_entry_id: uuid.UUID) -> LedgerEntry | None:
        return self.session.execute(
            select(LedgerEntry).where(
                LedgerEntry.firm_id == self.firm_id,
                LedgerEntry.id == ledger_entry_id,
            )
        ).scalar_one_or_none()

    def create(
        self,
        *,
        client_id: uuid.UUID,
        period_id: uuid.UUID,
        financial_account_id: uuid.UUID,
        source_system: str,
        external_transaction_ref: str,
        idempotency_key: str,
        transaction_date: date,
        direction: str,
        amount: Decimal,
        currency: str,
        description: str,
        counterparty_name: str | None,
        raw_payload_hash: str,
    ) -> Transaction:
        tx = Transaction(
            firm_id=self.firm_id,
            client_id=client_id,
            period_id=period_id,
            financial_account_id=financial_account_id,
            source_system=source_system,
            external_transaction_ref=external_transaction_ref.strip(),
            idempotency_key=idempotency_key.strip(),
            transaction_date=transaction_date,
            direction=direction,
            amount=amount,
            currency=currency,
            description=description.strip(),
            counterparty_name=counterparty_name.strip() if counterparty_name else None,
            status="imported",
            raw_payload_hash=raw_payload_hash,
        )
        self.session.add(tx)
        self.session.flush()
        return tx

    def list_paginated(
        self,
        *,
        offset: int,
        limit: int,
        client_id: uuid.UUID | None = None,
        period_id: uuid.UUID | None = None,
        financial_account_id: uuid.UUID | None = None,
        status: str | None = None,
        direction: str | None = None,
        sort_by: str = "transaction_date",
        sort_order: str = "desc",
        enforce_client_grants: bool = False,
        actor_membership_id: uuid.UUID | None = None,
    ) -> tuple[list[Transaction], int]:
        if sort_by not in _TX_SORT_COLUMNS:
            raise ValidationError(f"Unsupported sort_by field '{sort_by}'")
        sort_col = _TX_SORT_COLUMNS[sort_by]
        order_expr = sort_col.asc() if sort_order == "asc" else sort_col.desc()

        base = select(Transaction).where(Transaction.firm_id == self.firm_id)
        if client_id is not None:
            base = base.where(Transaction.client_id == client_id)
        if period_id is not None:
            base = base.where(Transaction.period_id == period_id)
        if financial_account_id is not None:
            base = base.where(Transaction.financial_account_id == financial_account_id)
        if status is not None:
            base = base.where(Transaction.status == status)
        if direction is not None:
            base = base.where(Transaction.direction == direction)
        if enforce_client_grants:
            if actor_membership_id is None:
                return [], 0
            base = base.where(
                select(ClientAccessGrant.id)
                .where(
                    ClientAccessGrant.firm_id == self.firm_id,
                    ClientAccessGrant.membership_id == actor_membership_id,
                    ClientAccessGrant.client_id == Transaction.client_id,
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
