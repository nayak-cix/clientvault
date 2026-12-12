"""Domains 4-8: Clients, Accounting Periods, Close Checklists, CoA, Accounts, Transactions, Ledger."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from ..base import Base, CreatedAtMixin, TimestampMixin, UUIDPrimaryKeyMixin


class Client(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Legal entity managed by a tenant accounting firm."""

    __tablename__ = "clients"
    __table_args__ = (
        UniqueConstraint("firm_id", "id", name="firm_id_id"),
        UniqueConstraint("firm_id", "client_code", name="firm_id_client_code"),
        CheckConstraint(
            "functional_currency ~ '^[A-Z]{3}$'",
            name="functional_currency_iso4217",
        ),
        CheckConstraint(
            "status IN ('active', 'onboarding', 'inactive', 'archived')",
            name="status_valid",
        ),
        Index("ix_clients_firm_status", "firm_id", "status"),
    )

    firm_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("firms.id", ondelete="RESTRICT"),
        nullable=False,
    )
    client_code: Mapped[str] = mapped_column(String(64), nullable=False)
    legal_name: Mapped[str] = mapped_column(String(255), nullable=False)
    sector: Mapped[str | None] = mapped_column(String(120), nullable=True)
    registration_ref: Mapped[str | None] = mapped_column(String(120), nullable=True)
    functional_currency: Mapped[str] = mapped_column(String(3), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="active")


class AccountingPeriod(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Monthly or periodic close cycle scoped to a firm and client entity."""

    __tablename__ = "accounting_periods"
    __table_args__ = (
        UniqueConstraint("firm_id", "id", name="firm_id_id"),
        UniqueConstraint(
            "firm_id", "client_id", "period_code", name="firm_client_period"
        ),
        ForeignKeyConstraint(
            ["firm_id", "client_id"],
            ["clients.firm_id", "clients.id"],
            ondelete="RESTRICT",
            name="fk_periods_firm_client",
        ),
        ForeignKeyConstraint(
            ["firm_id", "closed_by_membership_id"],
            ["firm_memberships.firm_id", "firm_memberships.id"],
            ondelete="RESTRICT",
            name="fk_periods_closed_by",
        ),
        CheckConstraint("end_date >= start_date", name="date_range_valid"),
        CheckConstraint(
            "close_status IN ('open', 'in_progress', 'in_review', 'closed', 'reopened')",
            name="close_status_valid",
        ),
        CheckConstraint(
            "close_progress_pct >= 0 AND close_progress_pct <= 100",
            name="close_progress_range",
        ),
        Index("ix_periods_firm_client_status", "firm_id", "client_id", "close_status"),
    )

    firm_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    client_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    period_code: Mapped[str] = mapped_column(String(32), nullable=False)
    period_name: Mapped[str] = mapped_column(String(64), nullable=False)
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date] = mapped_column(Date, nullable=False)
    close_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="open"
    )
    close_progress_pct: Mapped[Decimal] = mapped_column(
        Numeric(5, 2), nullable=False, default=Decimal("0.00")
    )
    closed_by_membership_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    closed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    reopened_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)


class CloseChecklistItem(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Structured close readiness task and blocker tracker per period."""

    __tablename__ = "close_checklist_items"
    __table_args__ = (
        ForeignKeyConstraint(
            ["firm_id", "period_id"],
            ["accounting_periods.firm_id", "accounting_periods.id"],
            ondelete="RESTRICT",
            name="fk_checklist_period",
        ),
        ForeignKeyConstraint(
            ["firm_id", "client_id"],
            ["clients.firm_id", "clients.id"],
            ondelete="RESTRICT",
            name="fk_checklist_client",
        ),
        ForeignKeyConstraint(
            ["firm_id", "owner_membership_id"],
            ["firm_memberships.firm_id", "firm_memberships.id"],
            ondelete="SET NULL",
            name="fk_checklist_owner",
        ),
        CheckConstraint(
            "status IN ('pending', 'in_progress', 'blocked', 'completed', 'waived')",
            name="status_valid",
        ),
        Index("ix_checklist_firm_period", "firm_id", "period_id", "status"),
    )

    firm_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    period_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    client_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    category: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending")
    is_blocker: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    owner_membership_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    due_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)


class ChartOfAccount(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Client-specific general ledger chart of accounts."""

    __tablename__ = "chart_of_accounts"
    __table_args__ = (
        UniqueConstraint("firm_id", "id", name="firm_id_id"),
        UniqueConstraint(
            "firm_id", "client_id", "account_code", name="firm_client_account_code"
        ),
        ForeignKeyConstraint(
            ["firm_id", "client_id"],
            ["clients.firm_id", "clients.id"],
            ondelete="RESTRICT",
            name="fk_coa_client",
        ),
        ForeignKeyConstraint(
            ["firm_id", "parent_account_id"],
            ["chart_of_accounts.firm_id", "chart_of_accounts.id"],
            ondelete="RESTRICT",
            name="fk_coa_parent",
        ),
        CheckConstraint(
            "account_type IN ('asset', 'liability', 'equity', 'revenue', 'expense')",
            name="account_type_valid",
        ),
        CheckConstraint(
            "normal_balance IN ('debit', 'credit')",
            name="normal_balance_valid",
        ),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="currency_iso4217"),
        Index("ix_coa_firm_client", "firm_id", "client_id"),
    )

    firm_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    client_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    account_code: Mapped[str] = mapped_column(String(40), nullable=False)
    account_name: Mapped[str] = mapped_column(String(255), nullable=False)
    account_type: Mapped[str] = mapped_column(String(32), nullable=False)
    normal_balance: Mapped[str] = mapped_column(String(16), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    parent_account_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class FinancialAccount(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """External bank, payment gateway, or sub-ledger account mapped to a GL account."""

    __tablename__ = "financial_accounts"
    __table_args__ = (
        UniqueConstraint("firm_id", "id", name="firm_id_id"),
        ForeignKeyConstraint(
            ["firm_id", "client_id"],
            ["clients.firm_id", "clients.id"],
            ondelete="RESTRICT",
            name="fk_fin_acc_client",
        ),
        ForeignKeyConstraint(
            ["firm_id", "gl_account_id"],
            ["chart_of_accounts.firm_id", "chart_of_accounts.id"],
            ondelete="RESTRICT",
            name="fk_fin_acc_gl",
        ),
        CheckConstraint(
            "account_kind IN ('bank', 'credit_card', 'payment_gateway', 'ap_subledger', 'ar_subledger', 'payroll', 'clearing')",
            name="account_kind_valid",
        ),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="currency_iso4217"),
        CheckConstraint(
            "status IN ('active', 'inactive', 'closed')",
            name="status_valid",
        ),
        Index("ix_fin_acc_firm_client", "firm_id", "client_id"),
    )

    firm_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    client_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    gl_account_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    account_name: Mapped[str] = mapped_column(String(255), nullable=False)
    account_kind: Mapped[str] = mapped_column(String(32), nullable=False)
    institution_name: Mapped[str | None] = mapped_column(String(160), nullable=True)
    account_mask: Mapped[str | None] = mapped_column(String(32), nullable=True)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="active")
    last_reconciled_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class Transaction(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Immutable imported or source financial transaction record."""

    __tablename__ = "transactions"
    __table_args__ = (
        UniqueConstraint("firm_id", "id", name="firm_id_id"),
        UniqueConstraint(
            "firm_id",
            "financial_account_id",
            "external_transaction_ref",
            name="firm_acc_ext_ref",
        ),
        UniqueConstraint("firm_id", "idempotency_key", name="firm_idempotency_key"),
        ForeignKeyConstraint(
            ["firm_id", "client_id"],
            ["clients.firm_id", "clients.id"],
            ondelete="RESTRICT",
            name="fk_tx_client",
        ),
        ForeignKeyConstraint(
            ["firm_id", "period_id"],
            ["accounting_periods.firm_id", "accounting_periods.id"],
            ondelete="RESTRICT",
            name="fk_tx_period",
        ),
        ForeignKeyConstraint(
            ["firm_id", "financial_account_id"],
            ["financial_accounts.firm_id", "financial_accounts.id"],
            ondelete="RESTRICT",
            name="fk_tx_fin_acc",
        ),
        ForeignKeyConstraint(
            ["firm_id", "reverses_transaction_id"],
            ["transactions.firm_id", "transactions.id"],
            ondelete="RESTRICT",
            name="fk_tx_reverses",
        ),
        CheckConstraint(
            "source_system IN ('bank_statement', 'general_ledger', 'ap_invoice', 'settlement_report', 'payroll', 'manual_upload')",
            name="source_system_valid",
        ),
        CheckConstraint("direction IN ('debit', 'credit')", name="direction_valid"),
        CheckConstraint("amount > 0", name="amount_positive"),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="currency_iso4217"),
        CheckConstraint(
            "status IN ('imported', 'posted', 'reconciled', 'reversed', 'voided')",
            name="status_valid",
        ),
        CheckConstraint(
            "raw_payload_hash ~ '^[0-9a-f]{64}$'",
            name="raw_payload_hash_sha256",
        ),
        Index(
            "ix_tx_firm_period_account",
            "firm_id",
            "period_id",
            "financial_account_id",
            "transaction_date",
        ),
    )

    firm_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    client_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    period_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    financial_account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False
    )
    source_system: Mapped[str] = mapped_column(String(64), nullable=False)
    external_transaction_ref: Mapped[str] = mapped_column(String(160), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(160), nullable=False)
    transaction_date: Mapped[date] = mapped_column(Date, nullable=False)
    posted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    direction: Mapped[str] = mapped_column(String(16), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    counterparty_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="imported")
    reverses_transaction_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    raw_payload_hash: Mapped[str] = mapped_column(String(64), nullable=False)


class LedgerEntry(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """General ledger posting line with explicit reversal tracking."""

    __tablename__ = "ledger_entries"
    __table_args__ = (
        UniqueConstraint("firm_id", "id", name="firm_id_id"),
        ForeignKeyConstraint(
            ["firm_id", "client_id"],
            ["clients.firm_id", "clients.id"],
            ondelete="RESTRICT",
            name="fk_le_client",
        ),
        ForeignKeyConstraint(
            ["firm_id", "period_id"],
            ["accounting_periods.firm_id", "accounting_periods.id"],
            ondelete="RESTRICT",
            name="fk_le_period",
        ),
        ForeignKeyConstraint(
            ["firm_id", "gl_account_id"],
            ["chart_of_accounts.firm_id", "chart_of_accounts.id"],
            ondelete="RESTRICT",
            name="fk_le_coa",
        ),
        ForeignKeyConstraint(
            ["firm_id", "transaction_id"],
            ["transactions.firm_id", "transactions.id"],
            ondelete="RESTRICT",
            name="fk_le_tx",
        ),
        ForeignKeyConstraint(
            ["firm_id", "reverses_entry_id"],
            ["ledger_entries.firm_id", "ledger_entries.id"],
            ondelete="RESTRICT",
            name="fk_le_reverses",
        ),
        ForeignKeyConstraint(
            ["firm_id", "approved_by_membership_id"],
            ["firm_memberships.firm_id", "firm_memberships.id"],
            ondelete="RESTRICT",
            name="fk_le_approved_by",
        ),
        CheckConstraint("debit_amount >= 0", name="debit_non_negative"),
        CheckConstraint("credit_amount >= 0", name="credit_non_negative"),
        CheckConstraint(
            "(debit_amount > 0 AND credit_amount = 0) OR (credit_amount > 0 AND debit_amount = 0)",
            name="single_sided_posting",
        ),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="currency_iso4217"),
        CheckConstraint(
            "status IN ('draft', 'posted', 'reversed')",
            name="status_valid",
        ),
        Index(
            "ix_le_firm_period_gl",
            "firm_id",
            "period_id",
            "gl_account_id",
            "entry_date",
        ),
    )

    firm_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    client_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    period_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    gl_account_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    transaction_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    journal_batch_ref: Mapped[str] = mapped_column(String(120), nullable=False)
    entry_date: Mapped[date] = mapped_column(Date, nullable=False)
    debit_amount: Mapped[Decimal] = mapped_column(
        Numeric(18, 4), nullable=False, default=Decimal("0.0000")
    )
    credit_amount: Mapped[Decimal] = mapped_column(
        Numeric(18, 4), nullable=False, default=Decimal("0.0000")
    )
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="draft")
    reverses_entry_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    approved_by_membership_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
