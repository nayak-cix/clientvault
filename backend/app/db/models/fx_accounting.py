"""MC-02B ORM models for FX revaluation runs, settlement allocations, and presentation translations."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKeyConstraint,
    Index,
    Numeric,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from ..base import Base, CreatedAtMixin, TimestampMixin, UUIDPrimaryKeyMixin


class FxRevaluationRun(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Period-end monetary FX remeasurement run header."""

    __tablename__ = "fx_revaluation_runs"
    __table_args__ = (
        UniqueConstraint("firm_id", "id", name="uq_fxrev_firm_id"),
        UniqueConstraint("firm_id", "idempotency_key", name="uq_fxrev_firm_idempotency_key"),
        ForeignKeyConstraint(["firm_id"], ["firms.id"], ondelete="RESTRICT", name="fk_fxrev_firm"),
        ForeignKeyConstraint(["firm_id", "client_id"], ["clients.firm_id", "clients.id"], ondelete="RESTRICT", name="fk_fxrev_client"),
        ForeignKeyConstraint(["firm_id", "period_id"], ["accounting_periods.firm_id", "accounting_periods.id"], ondelete="RESTRICT", name="fk_fxrev_period"),
        ForeignKeyConstraint(["firm_id", "journal_entry_id"], ["journal_entries.firm_id", "journal_entries.id"], ondelete="RESTRICT", name="fk_fxrev_je"),
        ForeignKeyConstraint(["firm_id", "reversal_journal_entry_id"], ["journal_entries.firm_id", "journal_entries.id"], ondelete="RESTRICT", name="fk_fxrev_rev_je"),
        ForeignKeyConstraint(["firm_id", "created_by_membership_id"], ["firm_memberships.firm_id", "firm_memberships.id"], ondelete="RESTRICT", name="fk_fxrev_creator"),
        ForeignKeyConstraint(["firm_id", "approved_by_membership_id"], ["firm_memberships.firm_id", "firm_memberships.id"], ondelete="RESTRICT", name="fk_fxrev_approver"),
        CheckConstraint("functional_currency ~ '^[A-Z]{3}$'", name="func_ccy_iso"),
        CheckConstraint("status IN ('draft', 'pending_approval', 'posted', 'reversed', 'cancelled')", name="status_valid"),
        CheckConstraint("reversal_policy_applied IN ('no_reversal_cumulative', 'auto_reverse_next_period')", name="reversal_policy_valid"),
        Index(
            "uq_fxrev_posted_reversal_je",
            "firm_id",
            "reversal_journal_entry_id",
            unique=True,
            postgresql_where=text("reversal_journal_entry_id IS NOT NULL"),
        ),
        Index("ix_fxrev_firm_client_period", "firm_id", "client_id", "period_id", "valuation_date"),
    )

    firm_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    client_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    period_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    valuation_date: Mapped[date] = mapped_column(Date, nullable=False)
    closing_rate_as_of: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    rate_source: Mapped[str | None] = mapped_column(String(64), nullable=True)
    reversal_policy_applied: Mapped[str] = mapped_column(String(32), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(160), nullable=False)
    functional_currency: Mapped[str] = mapped_column(String(3), nullable=False)
    net_unrealized_fx_pnl: Mapped[Decimal] = mapped_column(
        Numeric(18, 4), nullable=False, default=Decimal("0.0000"), server_default=text("0.0000")
    )
    net_unrealized_fx_oci: Mapped[Decimal] = mapped_column(
        Numeric(18, 4), nullable=False, default=Decimal("0.0000"), server_default=text("0.0000")
    )
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="draft", server_default=text("'draft'")
    )
    journal_entry_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    reversal_journal_entry_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    created_by_membership_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    approved_by_membership_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    posted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class FxRevaluationLine(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Immutable per-account, per-currency monetary remeasurement detail line."""

    __tablename__ = "fx_revaluation_lines"
    __table_args__ = (
        UniqueConstraint("firm_id", "revaluation_run_id", "gl_account_id", "foreign_currency", name="uq_fxrevl_run_acc_ccy"),
        ForeignKeyConstraint(["firm_id", "revaluation_run_id"], ["fx_revaluation_runs.firm_id", "fx_revaluation_runs.id"], ondelete="RESTRICT", name="fk_fxrevl_run"),
        ForeignKeyConstraint(["firm_id", "client_id"], ["clients.firm_id", "clients.id"], ondelete="RESTRICT", name="fk_fxrevl_client"),
        ForeignKeyConstraint(["firm_id", "gl_account_id"], ["chart_of_accounts.firm_id", "chart_of_accounts.id"], ondelete="RESTRICT", name="fk_fxrevl_coa"),
        ForeignKeyConstraint(["firm_id", "fx_rate_id"], ["fx_rates.firm_id", "fx_rates.id"], ondelete="RESTRICT", name="fk_fxrevl_rate"),
        CheckConstraint("foreign_currency ~ '^[A-Z]{3}$'", name="ccy_iso"),
        CheckConstraint("applied_rate > 0", name="rate_positive"),
        CheckConstraint("conversion_direction IN ('direct', 'inverse')", name="dir_valid"),
        CheckConstraint("oci_or_pnl IN ('pnl', 'oci')", name="oci_or_pnl_valid"),
    )

    firm_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    revaluation_run_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    client_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    gl_account_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    foreign_currency: Mapped[str] = mapped_column(String(3), nullable=False)
    foreign_balance_signed: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    prior_carrying_functional: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    remeasured_functional: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    unrealized_fx_delta: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    oci_or_pnl: Mapped[str] = mapped_column(String(16), nullable=False)
    fx_rate_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    applied_rate: Mapped[Decimal] = mapped_column(Numeric(24, 12), nullable=False)
    conversion_direction: Mapped[str] = mapped_column(String(16), nullable=False)
    rate_source: Mapped[str] = mapped_column(String(64), nullable=False)
    rate_effective_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class SettlementAllocation(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Immutable settlement allocation linking payments to originating monetary items."""

    __tablename__ = "settlement_allocations"
    __table_args__ = (
        UniqueConstraint("firm_id", "id", name="uq_setalloc_firm_id"),
        UniqueConstraint("firm_id", "idempotency_key", name="uq_setalloc_firm_idempotency_key"),
        ForeignKeyConstraint(["firm_id"], ["firms.id"], ondelete="RESTRICT", name="fk_setalloc_firm"),
        ForeignKeyConstraint(["firm_id", "client_id"], ["clients.firm_id", "clients.id"], ondelete="RESTRICT", name="fk_setalloc_client"),
        ForeignKeyConstraint(["firm_id", "period_id"], ["accounting_periods.firm_id", "accounting_periods.id"], ondelete="RESTRICT", name="fk_setalloc_period"),
        ForeignKeyConstraint(["firm_id", "origin_ledger_entry_id"], ["ledger_entries.firm_id", "ledger_entries.id"], ondelete="RESTRICT", name="fk_setalloc_origin_le"),
        ForeignKeyConstraint(["firm_id", "origin_transaction_id"], ["transactions.firm_id", "transactions.id"], ondelete="RESTRICT", name="fk_setalloc_origin_tx"),
        ForeignKeyConstraint(["firm_id", "settlement_transaction_id"], ["transactions.firm_id", "transactions.id"], ondelete="RESTRICT", name="fk_setalloc_settle_tx"),
        ForeignKeyConstraint(["firm_id", "settlement_journal_entry_id"], ["journal_entries.firm_id", "journal_entries.id"], ondelete="RESTRICT", name="fk_setalloc_je"),
        ForeignKeyConstraint(["firm_id", "fx_rate_id"], ["fx_rates.firm_id", "fx_rates.id"], ondelete="RESTRICT", name="fk_setalloc_rate"),
        ForeignKeyConstraint(["firm_id", "created_by_membership_id"], ["firm_memberships.firm_id", "firm_memberships.id"], ondelete="RESTRICT", name="fk_setalloc_creator"),
        CheckConstraint("allocated_original_amount > 0", name="orig_positive"),
        CheckConstraint("settlement_applied_rate > 0", name="rate_positive"),
        CheckConstraint("original_currency ~ '^[A-Z]{3}$'", name="orig_ccy_iso"),
        CheckConstraint("functional_currency ~ '^[A-Z]{3}$'", name="func_ccy_iso"),
        CheckConstraint("conversion_direction IN ('direct', 'inverse', 'identity')", name="dir_valid"),
        CheckConstraint("carrying_basis_policy IN ('no_reversal_cumulative', 'auto_reverse_next_period')", name="basis_valid"),
        Index("ix_setalloc_firm_origin_le", "firm_id", "origin_ledger_entry_id", "settlement_date"),
    )

    firm_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    client_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    period_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(160), nullable=False)
    origin_ledger_entry_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    origin_transaction_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    settlement_transaction_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    settlement_journal_entry_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    settlement_date: Mapped[date] = mapped_column(Date, nullable=False)
    original_currency: Mapped[str] = mapped_column(String(3), nullable=False)
    functional_currency: Mapped[str] = mapped_column(String(3), nullable=False)
    allocated_original_amount: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    carrying_basis_policy: Mapped[str] = mapped_column(String(32), nullable=False)
    derecognized_carrying_functional: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    settlement_functional_amount: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    realized_fx_diff_functional: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    fx_rate_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    settlement_applied_rate: Mapped[Decimal] = mapped_column(Numeric(24, 12), nullable=False)
    conversion_direction: Mapped[str] = mapped_column(String(16), nullable=False)
    rate_source: Mapped[str | None] = mapped_column(String(64), nullable=True)
    rate_effective_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by_membership_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)


class PresentationTranslationRun(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Immutable non-mutating functional-to-presentation currency reporting translation snapshot."""

    __tablename__ = "presentation_translation_runs"
    __table_args__ = (
        UniqueConstraint("firm_id", "id", name="uq_ptrun_firm_id"),
        UniqueConstraint("firm_id", "idempotency_key", name="uq_ptrun_firm_idempotency_key"),
        ForeignKeyConstraint(["firm_id"], ["firms.id"], ondelete="RESTRICT", name="fk_ptrun_firm"),
        ForeignKeyConstraint(["firm_id", "client_id"], ["clients.firm_id", "clients.id"], ondelete="RESTRICT", name="fk_ptrun_client"),
        ForeignKeyConstraint(["firm_id", "period_id"], ["accounting_periods.firm_id", "accounting_periods.id"], ondelete="RESTRICT", name="fk_ptrun_period"),
        ForeignKeyConstraint(["firm_id", "closing_fx_rate_id"], ["fx_rates.firm_id", "fx_rates.id"], ondelete="RESTRICT", name="fk_ptrun_close_rate"),
        ForeignKeyConstraint(["firm_id", "average_fx_rate_id"], ["fx_rates.firm_id", "fx_rates.id"], ondelete="RESTRICT", name="fk_ptrun_avg_rate"),
        ForeignKeyConstraint(["firm_id", "created_by_membership_id"], ["firm_memberships.firm_id", "firm_memberships.id"], ondelete="RESTRICT", name="fk_ptrun_creator"),
        CheckConstraint("functional_currency ~ '^[A-Z]{3}$'", name="func_ccy_iso"),
        CheckConstraint("presentation_currency ~ '^[A-Z]{3}$'", name="pres_ccy_iso"),
        CheckConstraint("closing_applied_rate > 0", name="close_rate_pos"),
        CheckConstraint("average_applied_rate IS NULL OR average_applied_rate > 0", name="avg_rate_pos"),
        CheckConstraint("income_expense_method IN ('transaction_date', 'period_average')", name="ie_method_valid"),
        Index("ix_ptrun_firm_client_period", "firm_id", "client_id", "period_id", "presentation_currency"),
        Index("ix_ptrun_firm_consol_batch", "firm_id", "consolidation_batch_id"),
    )

    firm_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    client_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    period_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    consolidation_batch_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    idempotency_key: Mapped[str] = mapped_column(String(160), nullable=False)
    as_of_date: Mapped[date] = mapped_column(Date, nullable=False)
    functional_currency: Mapped[str] = mapped_column(String(3), nullable=False)
    presentation_currency: Mapped[str] = mapped_column(String(3), nullable=False)
    income_expense_method: Mapped[str] = mapped_column(String(24), nullable=False)
    closing_fx_rate_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    closing_applied_rate: Mapped[Decimal] = mapped_column(Numeric(24, 12), nullable=False)
    average_fx_rate_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    average_applied_rate: Mapped[Decimal | None] = mapped_column(Numeric(24, 12), nullable=True)
    total_assets_presentation: Mapped[Decimal] = mapped_column(
        Numeric(18, 4), nullable=False, default=Decimal("0.0000"), server_default=text("0.0000")
    )
    total_liabilities_presentation: Mapped[Decimal] = mapped_column(
        Numeric(18, 4), nullable=False, default=Decimal("0.0000"), server_default=text("0.0000")
    )
    total_equity_presentation: Mapped[Decimal] = mapped_column(
        Numeric(18, 4), nullable=False, default=Decimal("0.0000"), server_default=text("0.0000")
    )
    net_income_presentation: Mapped[Decimal] = mapped_column(
        Numeric(18, 4), nullable=False, default=Decimal("0.0000"), server_default=text("0.0000")
    )
    cta_oci_amount: Mapped[Decimal] = mapped_column(
        Numeric(18, 4), nullable=False, default=Decimal("0.0000"), server_default=text("0.0000")
    )
    rate_source: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_by_membership_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)


class PresentationTranslationLine(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Immutable per-account presentation-currency translated balance with rate provenance."""

    __tablename__ = "presentation_translation_lines"
    __table_args__ = (
        UniqueConstraint("firm_id", "translation_run_id", "gl_account_id", name="uq_ptline_run_acc"),
        ForeignKeyConstraint(["firm_id", "translation_run_id"], ["presentation_translation_runs.firm_id", "presentation_translation_runs.id"], ondelete="RESTRICT", name="fk_ptline_run"),
        ForeignKeyConstraint(["firm_id", "client_id"], ["clients.firm_id", "clients.id"], ondelete="RESTRICT", name="fk_ptline_client"),
        ForeignKeyConstraint(["firm_id", "gl_account_id"], ["chart_of_accounts.firm_id", "chart_of_accounts.id"], ondelete="RESTRICT", name="fk_ptline_coa"),
        ForeignKeyConstraint(["firm_id", "fx_rate_id"], ["fx_rates.firm_id", "fx_rates.id"], ondelete="RESTRICT", name="fk_ptline_rate"),
        CheckConstraint("rate_basis IN ('closing', 'average', 'transaction_date', 'historical', 'identity')", name="rate_basis_valid"),
        CheckConstraint("conversion_direction IN ('direct', 'inverse', 'identity')", name="dir_valid"),
        CheckConstraint("applied_rate > 0", name="rate_pos"),
    )

    firm_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    translation_run_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    client_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    gl_account_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    account_type: Mapped[str] = mapped_column(String(32), nullable=False)
    functional_balance_signed: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    presentation_balance_signed: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    rate_basis: Mapped[str] = mapped_column(String(24), nullable=False)
    applied_rate: Mapped[Decimal] = mapped_column(Numeric(24, 12), nullable=False)
    fx_rate_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    conversion_direction: Mapped[str] = mapped_column(String(16), nullable=False)
