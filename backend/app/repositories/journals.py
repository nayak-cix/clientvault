"""Tenant-scoped repository for functional-currency journal entries and ledger lines."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import func, select

from app.db.models.accounting import JournalEntry, LedgerEntry
from app.db.models.rag import ClientAccessGrant
from app.repositories.base import TenantScopedRepository


class JournalRepository(TenantScopedRepository[JournalEntry]):
    """Persists and queries double-entry journal headers and functional-currency ledger lines."""

    model = JournalEntry

    def get_by_id(
        self, journal_id: uuid.UUID, *, for_update: bool = False
    ) -> JournalEntry | None:
        stmt = select(JournalEntry).where(
            JournalEntry.firm_id == self.firm_id,
            JournalEntry.id == journal_id,
        )
        if for_update:
            stmt = stmt.with_for_update()
        return self.session.execute(stmt).scalar_one_or_none()

    def get_by_idempotency_key(self, idempotency_key: str) -> JournalEntry | None:
        stmt = select(JournalEntry).where(
            JournalEntry.firm_id == self.firm_id,
            JournalEntry.idempotency_key == idempotency_key,
        )
        return self.session.execute(stmt).scalar_one_or_none()

    def create_journal(
        self,
        *,
        client_id: uuid.UUID,
        period_id: uuid.UUID,
        journal_ref: str,
        idempotency_key: str,
        entry_kind: str,
        entry_date: date,
        description: str,
        functional_currency: str,
        total_functional_debit: Decimal,
        total_functional_credit: Decimal,
        requires_approval: bool,
        is_legacy_single_sided: bool,
        created_by_membership_id: uuid.UUID,
        source_object_type: str | None = None,
        source_object_id: uuid.UUID | None = None,
        reverses_journal_entry_id: uuid.UUID | None = None,
        supersedes_journal_entry_id: uuid.UUID | None = None,
        status: str = "draft",
        approved_by_membership_id: uuid.UUID | None = None,
        approval_rationale: str | None = None,
        posted_at: datetime | None = None,
    ) -> JournalEntry:
        je = JournalEntry(
            firm_id=self.firm_id,
            client_id=client_id,
            period_id=period_id,
            journal_ref=journal_ref.strip(),
            idempotency_key=idempotency_key.strip(),
            entry_kind=entry_kind,
            entry_date=entry_date,
            description=description.strip(),
            functional_currency=functional_currency,
            total_functional_debit=total_functional_debit,
            total_functional_credit=total_functional_credit,
            status=status,
            requires_approval=requires_approval,
            is_legacy_single_sided=is_legacy_single_sided,
            source_object_type=source_object_type,
            source_object_id=source_object_id,
            reverses_journal_entry_id=reverses_journal_entry_id,
            supersedes_journal_entry_id=supersedes_journal_entry_id,
            created_by_membership_id=created_by_membership_id,
            approved_by_membership_id=approved_by_membership_id,
            approval_rationale=approval_rationale,
            posted_at=posted_at,
        )
        self.session.add(je)
        self.session.flush()
        return je

    def add_line(
        self,
        *,
        journal_entry: JournalEntry,
        line_number: int,
        gl_account_id: uuid.UUID,
        transaction_id: uuid.UUID | None,
        transaction_currency: str,
        transaction_debit_amount: Decimal,
        transaction_credit_amount: Decimal,
        functional_debit_amount: Decimal,
        functional_credit_amount: Decimal,
        fx_rate_id: uuid.UUID | None,
        applied_rate: Decimal,
        conversion_direction: str,
        rate_source: str | None,
        rate_type: str | None,
        rate_effective_at: datetime | None,
        historical_fx_rate_id: uuid.UUID | None,
        historical_applied_rate: Decimal | None,
        fx_snapshot_id: uuid.UUID | None,
        oci_or_pnl: str | None,
        is_monetary_line: bool | None,
        settlement_group_id: uuid.UUID | None = None,
        is_rounding_plug: bool = False,
        status: str = "draft",
        approved_by_membership_id: uuid.UUID | None = None,
    ) -> LedgerEntry:
        line = LedgerEntry(
            firm_id=self.firm_id,
            client_id=journal_entry.client_id,
            period_id=journal_entry.period_id,
            gl_account_id=gl_account_id,
            transaction_id=transaction_id,
            journal_batch_ref=journal_entry.journal_ref,
            entry_date=journal_entry.entry_date,
            debit_amount=transaction_debit_amount,
            credit_amount=transaction_credit_amount,
            currency=transaction_currency,
            status=status,
            approved_by_membership_id=approved_by_membership_id,
            journal_entry_id=journal_entry.id,
            line_number=line_number,
            transaction_currency=transaction_currency,
            transaction_debit_amount=transaction_debit_amount,
            transaction_credit_amount=transaction_credit_amount,
            functional_currency=journal_entry.functional_currency,
            functional_debit_amount=functional_debit_amount,
            functional_credit_amount=functional_credit_amount,
            fx_rate_id=fx_rate_id,
            applied_rate=applied_rate,
            conversion_direction=conversion_direction,
            rate_source=rate_source,
            rate_type=rate_type,
            rate_effective_at=rate_effective_at,
            historical_fx_rate_id=historical_fx_rate_id,
            historical_applied_rate=historical_applied_rate,
            fx_snapshot_id=fx_snapshot_id,
            oci_or_pnl=oci_or_pnl,
            is_monetary_line=is_monetary_line,
            settlement_group_id=settlement_group_id,
            is_legacy_single_sided=journal_entry.is_legacy_single_sided,
            is_rounding_plug=is_rounding_plug,
        )
        self.session.add(line)
        self.session.flush()
        return line

    def list_lines(self, journal_id: uuid.UUID) -> list[LedgerEntry]:
        stmt = (
            select(LedgerEntry)
            .where(
                LedgerEntry.firm_id == self.firm_id,
                LedgerEntry.journal_entry_id == journal_id,
            )
            .order_by(LedgerEntry.line_number.asc(), LedgerEntry.created_at.asc())
        )
        return list(self.session.execute(stmt).scalars().all())

    def list_journals_paginated(
        self,
        *,
        client_id: uuid.UUID | None = None,
        period_id: uuid.UUID | None = None,
        status: str | None = None,
        entry_kind: str | None = None,
        enforce_client_grants: bool = False,
        actor_membership_id: uuid.UUID | None = None,
        offset: int = 0,
        limit: int = 50,
    ) -> tuple[list[JournalEntry], int]:
        stmt = select(JournalEntry).where(JournalEntry.firm_id == self.firm_id)
        if client_id is not None:
            stmt = stmt.where(JournalEntry.client_id == client_id)
        if period_id is not None:
            stmt = stmt.where(JournalEntry.period_id == period_id)
        if status is not None:
            stmt = stmt.where(JournalEntry.status == status)
        if entry_kind is not None:
            stmt = stmt.where(JournalEntry.entry_kind == entry_kind)
        if enforce_client_grants:
            if actor_membership_id is None:
                return [], 0
            grant_exists = (
                select(ClientAccessGrant.id)
                .where(
                    ClientAccessGrant.firm_id == self.firm_id,
                    ClientAccessGrant.membership_id == actor_membership_id,
                    ClientAccessGrant.client_id == JournalEntry.client_id,
                )
                .exists()
            )
            stmt = stmt.where(grant_exists)

        total = int(
            self.session.execute(
                select(func.count()).select_from(stmt.subquery())
            ).scalar_one()
        )
        rows = list(
            self.session.execute(
                stmt.order_by(JournalEntry.entry_date.desc(), JournalEntry.created_at.desc())
                .offset(offset)
                .limit(limit)
            )
            .scalars()
            .all()
        )
        return rows, total
