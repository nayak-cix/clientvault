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
        CheckConstraint(
            "monetary_classification IN ('monetary', 'non_monetary_historical', 'non_monetary_fair_value', 'not_applicable', 'unclassified')",
            name="monetary_classification_valid",
        ),
        CheckConstraint(
            "fx_treatment_role IN ('none', 'realized_gain_loss', 'unrealized_gain_loss', 'oci_translation_reserve', 'oci_fx_non_monetary', 'fx_rounding_variance')",
            name="fx_treatment_role_valid",
        ),
        CheckConstraint(
            "NOT fx_revalue_enabled OR monetary_classification = 'monetary'",
            name="revalue_requires_monetary",
        ),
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
    monetary_classification: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="unclassified",
        server_default=text("'unclassified'"),
    )
    fx_revalue_enabled: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )
    fx_treatment_role: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="none",
        server_default=text("'none'"),
    )
    historical_rate_tracking: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )
    is_net_investment_item: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )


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


class EntityFxPolicy(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Configurable IAS 21 functional-currency accounting policy (firm default or client override)."""

    __tablename__ = "entity_fx_policies"
    __table_args__ = (
        UniqueConstraint("firm_id", "id", name="uq_efxp_firm_id"),
        ForeignKeyConstraint(["firm_id"], ["firms.id"], ondelete="RESTRICT", name="fk_efxp_firm"),
        ForeignKeyConstraint(
            ["firm_id", "client_id"],
            ["clients.firm_id", "clients.id"],
            ondelete="RESTRICT",
            name="fk_efxp_client",
        ),
        ForeignKeyConstraint(
            ["firm_id", "default_unrealized_fx_gl_account_id"],
            ["chart_of_accounts.firm_id", "chart_of_accounts.id"],
            ondelete="RESTRICT",
            name="fk_efxp_unrealized_gl",
        ),
        ForeignKeyConstraint(
            ["firm_id", "default_realized_fx_gl_account_id"],
            ["chart_of_accounts.firm_id", "chart_of_accounts.id"],
            ondelete="RESTRICT",
            name="fk_efxp_realized_gl",
        ),
        ForeignKeyConstraint(
            ["firm_id", "default_oci_translation_gl_account_id"],
            ["chart_of_accounts.firm_id", "chart_of_accounts.id"],
            ondelete="RESTRICT",
            name="fk_efxp_oci_trans_gl",
        ),
        ForeignKeyConstraint(
            ["firm_id", "default_oci_non_monetary_gl_account_id"],
            ["chart_of_accounts.firm_id", "chart_of_accounts.id"],
            ondelete="RESTRICT",
            name="fk_efxp_oci_nonmon_gl",
        ),
        ForeignKeyConstraint(
            ["firm_id", "default_rounding_gl_account_id"],
            ["chart_of_accounts.firm_id", "chart_of_accounts.id"],
            ondelete="RESTRICT",
            name="fk_efxp_rounding_gl",
        ),
        ForeignKeyConstraint(
            ["firm_id", "updated_by_membership_id"],
            ["firm_memberships.firm_id", "firm_memberships.id"],
            ondelete="RESTRICT",
            name="fk_efxp_actor",
        ),
        CheckConstraint("version >= 1", name="version_positive"),
        CheckConstraint(
            "revaluation_reversal_policy IN ('no_reversal_cumulative', 'auto_reverse_next_period')",
            name="reversal_policy_valid",
        ),
        CheckConstraint(
            "spot_rate_max_age_hours IS NULL OR (spot_rate_max_age_hours >= 1 AND spot_rate_max_age_hours <= 8760)",
            name="spot_age_valid",
        ),
        CheckConstraint(
            "closing_rate_max_age_hours IS NULL OR (closing_rate_max_age_hours >= 1 AND closing_rate_max_age_hours <= 8760)",
            name="closing_age_valid",
        ),
        CheckConstraint(
            "rounding_policy IN ('ROUND_HALF_UP', 'ROUND_HALF_EVEN')",
            name="rounding_policy_valid",
        ),
        CheckConstraint(
            "max_rounding_residual_abs IS NULL OR max_rounding_residual_abs >= 0",
            name="max_rounding_non_negative",
        ),
        CheckConstraint(
            "income_expense_translation_method IN ('transaction_date', 'period_average')",
            name="ie_method_valid",
        ),
        Index(
            "uq_efxp_firm_default_active",
            "firm_id",
            unique=True,
            postgresql_where=text("client_id IS NULL AND is_active = true"),
        ),
        Index(
            "uq_efxp_client_active",
            "firm_id",
            "client_id",
            unique=True,
            postgresql_where=text("client_id IS NOT NULL AND is_active = true"),
        ),
    )

    firm_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    client_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default=text("1"))
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=text("true"))
    allow_legacy_single_sided_posting: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    revaluation_reversal_policy: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="no_reversal_cumulative",
        server_default=text("'no_reversal_cumulative'"),
    )
    non_monetary_fx_oci_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    spot_rate_max_age_hours: Mapped[int | None] = mapped_column(
        Integer, nullable=True, default=72, server_default=text("72")
    )
    closing_rate_max_age_hours: Mapped[int | None] = mapped_column(
        Integer, nullable=True, default=24, server_default=text("24")
    )
    preferred_rate_source: Mapped[str | None] = mapped_column(String(64), nullable=True)
    allow_inverse_rates: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    allow_cross_currency_gl_posting: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    rounding_policy: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
        default="ROUND_HALF_UP",
        server_default=text("'ROUND_HALF_UP'"),
    )
    max_rounding_residual_abs: Mapped[Decimal | None] = mapped_column(
        Numeric(18, 4), nullable=True
    )
    require_revaluation_before_close: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    auto_post_requires_approval: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    income_expense_translation_method: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
        default="transaction_date",
        server_default=text("'transaction_date'"),
    )
    hyperinflation_flag: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    default_unrealized_fx_gl_account_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    default_realized_fx_gl_account_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    default_oci_translation_gl_account_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    default_oci_non_monetary_gl_account_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    default_rounding_gl_account_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    updated_by_membership_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )


class JournalEntry(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Balanced functional-currency double-entry journal header with immutable approval governance."""

    __tablename__ = "journal_entries"
    __table_args__ = (
        UniqueConstraint("firm_id", "id", name="uq_je_firm_id"),
        UniqueConstraint("firm_id", "idempotency_key", name="uq_je_firm_idempotency_key"),
        UniqueConstraint("firm_id", "client_id", "journal_ref", name="uq_je_firm_client_ref"),
        ForeignKeyConstraint(["firm_id"], ["firms.id"], ondelete="RESTRICT", name="fk_je_firm"),
        ForeignKeyConstraint(
            ["firm_id", "client_id"],
            ["clients.firm_id", "clients.id"],
            ondelete="RESTRICT",
            name="fk_je_client",
        ),
        ForeignKeyConstraint(
            ["firm_id", "period_id"],
            ["accounting_periods.firm_id", "accounting_periods.id"],
            ondelete="RESTRICT",
            name="fk_je_period",
        ),
        ForeignKeyConstraint(
            ["firm_id", "reverses_journal_entry_id"],
            ["journal_entries.firm_id", "journal_entries.id"],
            ondelete="RESTRICT",
            name="fk_je_reverses",
        ),
        ForeignKeyConstraint(
            ["firm_id", "supersedes_journal_entry_id"],
            ["journal_entries.firm_id", "journal_entries.id"],
            ondelete="RESTRICT",
            name="fk_je_supersedes",
        ),
        ForeignKeyConstraint(
            ["firm_id", "created_by_membership_id"],
            ["firm_memberships.firm_id", "firm_memberships.id"],
            ondelete="RESTRICT",
            name="fk_je_creator",
        ),
        ForeignKeyConstraint(
            ["firm_id", "approved_by_membership_id"],
            ["firm_memberships.firm_id", "firm_memberships.id"],
            ondelete="RESTRICT",
            name="fk_je_approver",
        ),
        CheckConstraint(
            "entry_kind IN ('standard', 'initial_recognition', 'revaluation', 'revaluation_reversal', 'settlement', 'realized_fx', 'correction', 'opening_balance')",
            name="entry_kind_valid",
        ),
        CheckConstraint(
            "status IN ('draft', 'pending_approval', 'posted', 'reversed', 'superseded')",
            name="status_valid",
        ),
        CheckConstraint("functional_currency ~ '^[A-Z]{3}$'", name="functional_currency_iso"),
        CheckConstraint(
            "total_functional_debit >= 0 AND total_functional_credit >= 0",
            name="totals_non_negative",
        ),
        CheckConstraint("char_length(trim(description)) > 0", name="description_present"),
        CheckConstraint(
            "NOT requires_approval OR approved_by_membership_id IS NULL OR approved_by_membership_id <> created_by_membership_id",
            name="separation_of_duties",
        ),
        CheckConstraint(
            "NOT requires_approval OR status NOT IN ('posted', 'reversed') OR approved_by_membership_id IS NOT NULL",
            name="posted_requires_approval",
        ),
        CheckConstraint(
            "status NOT IN ('posted', 'reversed') OR is_legacy_single_sided = true OR (total_functional_debit = total_functional_credit AND total_functional_debit > 0)",
            name="balanced_posted",
        ),
        Index("ix_je_firm_client_period_date", "firm_id", "client_id", "period_id", "entry_date"),
        Index("ix_je_firm_status_kind", "firm_id", "status", "entry_kind"),
    )

    firm_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    client_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    period_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    journal_ref: Mapped[str] = mapped_column(String(120), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(160), nullable=False)
    entry_kind: Mapped[str] = mapped_column(String(32), nullable=False)
    entry_date: Mapped[date] = mapped_column(Date, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    functional_currency: Mapped[str] = mapped_column(String(3), nullable=False)
    total_functional_debit: Mapped[Decimal] = mapped_column(
        Numeric(18, 4), nullable=False, default=Decimal("0.0000"), server_default=text("0.0000")
    )
    total_functional_credit: Mapped[Decimal] = mapped_column(
        Numeric(18, 4), nullable=False, default=Decimal("0.0000"), server_default=text("0.0000")
    )
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="draft", server_default=text("'draft'")
    )
    requires_approval: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    is_legacy_single_sided: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    source_object_type: Mapped[str | None] = mapped_column(String(40), nullable=True)
    source_object_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    reverses_journal_entry_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    supersedes_journal_entry_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    created_by_membership_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    approved_by_membership_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    approval_rationale: Mapped[str | None] = mapped_column(Text, nullable=True)
    posted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class LedgerEntry(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """General ledger posting line with explicit reversal tracking and functional-currency FX provenance."""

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
        ForeignKeyConstraint(
            ["firm_id", "journal_entry_id"],
            ["journal_entries.firm_id", "journal_entries.id"],
            ondelete="RESTRICT",
            name="fk_le_journal_entry",
        ),
        ForeignKeyConstraint(
            ["firm_id", "fx_rate_id"],
            ["fx_rates.firm_id", "fx_rates.id"],
            ondelete="RESTRICT",
            name="fk_le_fx_rate",
        ),
        ForeignKeyConstraint(
            ["firm_id", "historical_fx_rate_id"],
            ["fx_rates.firm_id", "fx_rates.id"],
            ondelete="RESTRICT",
            name="fk_le_historical_fx_rate",
        ),
        ForeignKeyConstraint(
            ["firm_id", "fx_snapshot_id"],
            ["fx_translation_snapshots.firm_id", "fx_translation_snapshots.id"],
            ondelete="RESTRICT",
            name="fk_le_fx_snapshot",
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
        CheckConstraint(
            "transaction_currency IS NULL OR transaction_currency ~ '^[A-Z]{3}$'",
            name="tx_currency_iso",
        ),
        CheckConstraint(
            "functional_currency IS NULL OR functional_currency ~ '^[A-Z]{3}$'",
            name="func_currency_iso",
        ),
        CheckConstraint(
            "(transaction_debit_amount IS NULL OR transaction_debit_amount >= 0) AND (transaction_credit_amount IS NULL OR transaction_credit_amount >= 0)",
            name="tx_amounts_non_negative",
        ),
        CheckConstraint(
            "(functional_debit_amount IS NULL OR functional_debit_amount >= 0) AND (functional_credit_amount IS NULL OR functional_credit_amount >= 0)",
            name="func_amounts_non_negative",
        ),
        CheckConstraint(
            "functional_debit_amount IS NULL OR functional_credit_amount IS NULL OR "
            "((functional_debit_amount > 0 AND functional_credit_amount = 0) OR "
            "(functional_credit_amount > 0 AND functional_debit_amount = 0))",
            name="func_single_sided",
        ),
        CheckConstraint("applied_rate IS NULL OR applied_rate > 0", name="applied_rate_positive"),
        CheckConstraint(
            "historical_applied_rate IS NULL OR historical_applied_rate > 0",
            name="hist_rate_positive",
        ),
        CheckConstraint(
            "conversion_direction IS NULL OR conversion_direction IN ('direct', 'inverse', 'identity')",
            name="conversion_direction_valid",
        ),
        CheckConstraint(
            "rate_type IS NULL OR rate_type IN ('spot', 'closing', 'average', 'fixed_contract')",
            name="rate_type_valid",
        ),
        CheckConstraint(
            "oci_or_pnl IS NULL OR oci_or_pnl IN ('pnl', 'oci', 'equity', 'none')",
            name="oci_or_pnl_valid",
        ),
        CheckConstraint("line_number IS NULL OR line_number >= 1", name="line_number_positive"),
        Index(
            "ix_le_firm_period_gl",
            "firm_id",
            "period_id",
            "gl_account_id",
            "entry_date",
        ),
        Index(
            "uq_le_journal_line",
            "firm_id",
            "journal_entry_id",
            "line_number",
            unique=True,
            postgresql_where=text("journal_entry_id IS NOT NULL AND line_number IS NOT NULL"),
        ),
        Index("ix_le_firm_journal", "firm_id", "journal_entry_id"),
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
    journal_entry_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    line_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    transaction_currency: Mapped[str | None] = mapped_column(String(3), nullable=True)
    transaction_debit_amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 4), nullable=True)
    transaction_credit_amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 4), nullable=True)
    functional_currency: Mapped[str | None] = mapped_column(String(3), nullable=True)
    functional_debit_amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 4), nullable=True)
    functional_credit_amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 4), nullable=True)
    fx_rate_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    applied_rate: Mapped[Decimal | None] = mapped_column(Numeric(24, 12), nullable=True)
    conversion_direction: Mapped[str | None] = mapped_column(String(16), nullable=True)
    rate_source: Mapped[str | None] = mapped_column(String(64), nullable=True)
    rate_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    rate_effective_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    historical_fx_rate_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    historical_applied_rate: Mapped[Decimal | None] = mapped_column(Numeric(24, 12), nullable=True)
    fx_snapshot_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    oci_or_pnl: Mapped[str | None] = mapped_column(String(16), nullable=True)
    is_monetary_line: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    settlement_group_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    is_legacy_single_sided: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    is_rounding_plug: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
