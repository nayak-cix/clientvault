"""Multi-currency FX rate and immutable translation snapshot ORM models."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKeyConstraint,
    Index,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from ..base import Base, CreatedAtMixin, UUIDPrimaryKeyMixin


class FxRate(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Immutable, tenant-scoped historical foreign-exchange rate record.

    Semantics: ``exchange_rate`` = units of ``to_currency`` per 1 unit of ``from_currency``.
    Example: 1 USD = 0.92000000 EUR -> 100 USD * 0.92 = 92.00 EUR.
    """

    __tablename__ = "fx_rates"
    __table_args__ = (
        UniqueConstraint("firm_id", "id", name="uq_fxr_firm_id"),
        UniqueConstraint(
            "firm_id",
            "from_currency",
            "to_currency",
            "rate_source",
            "rate_type",
            "effective_at",
            name="uq_fxr_firm_pair_source_type_effective",
        ),
        ForeignKeyConstraint(
            ["firm_id"], ["firms.id"], ondelete="RESTRICT", name="fk_fxr_firm"
        ),
        ForeignKeyConstraint(
            ["firm_id", "created_by_membership_id"],
            ["firm_memberships.firm_id", "firm_memberships.id"],
            ondelete="RESTRICT",
            name="fk_fxr_creator",
        ),
        CheckConstraint("from_currency ~ '^[A-Z]{3}$'", name="from_currency_iso"),
        CheckConstraint("to_currency ~ '^[A-Z]{3}$'", name="to_currency_iso"),
        CheckConstraint("from_currency <> to_currency", name="distinct_currencies"),
        CheckConstraint("exchange_rate > 0", name="exchange_rate_positive"),
        CheckConstraint("char_length(trim(rate_source)) > 0", name="rate_source_present"),
        CheckConstraint(
            "rate_type IN ('spot', 'closing', 'average', 'fixed_contract')",
            name="rate_type_valid",
        ),
        Index(
            "ix_fxr_firm_pair_lookup",
            "firm_id",
            "from_currency",
            "to_currency",
            "rate_source",
            "rate_type",
            "effective_at",
        ),
    )

    firm_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    from_currency: Mapped[str] = mapped_column(String(3), nullable=False)
    to_currency: Mapped[str] = mapped_column(String(3), nullable=False)
    exchange_rate: Mapped[Decimal] = mapped_column(Numeric(24, 8), nullable=False)
    rate_source: Mapped[str] = mapped_column(String(64), nullable=False)
    rate_type: Mapped[str] = mapped_column(String(32), nullable=False)
    effective_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    created_by_membership_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False
    )
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)


class FxTranslationSnapshot(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Append-only FX conversion provenance and period/event revaluation snapshot."""

    __tablename__ = "fx_translation_snapshots"
    __table_args__ = (
        UniqueConstraint("firm_id", "id", name="uq_fxsnap_firm_id"),
        ForeignKeyConstraint(
            ["firm_id"], ["firms.id"], ondelete="RESTRICT", name="fk_fxsnap_firm"
        ),
        ForeignKeyConstraint(
            ["firm_id", "client_id"],
            ["clients.firm_id", "clients.id"],
            ondelete="RESTRICT",
            name="fk_fxsnap_client",
        ),
        ForeignKeyConstraint(
            ["firm_id", "fx_rate_id"],
            ["fx_rates.firm_id", "fx_rates.id"],
            ondelete="RESTRICT",
            name="fk_fxsnap_rate",
        ),
        ForeignKeyConstraint(
            ["firm_id", "supersedes_snapshot_id"],
            ["fx_translation_snapshots.firm_id", "fx_translation_snapshots.id"],
            ondelete="RESTRICT",
            name="fk_fxsnap_supersedes",
        ),
        ForeignKeyConstraint(
            ["firm_id", "created_by_membership_id"],
            ["firm_memberships.firm_id", "firm_memberships.id"],
            ondelete="RESTRICT",
            name="fk_fxsnap_creator",
        ),
        CheckConstraint(
            "source_object_type IN ('transaction', 'exception', 'reconciliation_run', 'accounting_period', 'financial_amount')",
            name="source_object_type_valid",
        ),
        CheckConstraint("original_currency ~ '^[A-Z]{3}$'", name="original_currency_iso"),
        CheckConstraint("target_currency ~ '^[A-Z]{3}$'", name="target_currency_iso"),
        CheckConstraint(
            "original_currency <> target_currency", name="distinct_currencies"
        ),
        CheckConstraint(
            "target_scope IN ('client_functional', 'firm_reporting', 'ad_hoc')",
            name="target_scope_valid",
        ),
        CheckConstraint("applied_rate > 0", name="applied_rate_positive"),
        CheckConstraint(
            "conversion_direction IN ('direct', 'inverse')",
            name="conversion_direction_valid",
        ),
        CheckConstraint(
            "rate_type IN ('spot', 'closing', 'average', 'fixed_contract')",
            name="rate_type_valid",
        ),
        CheckConstraint(
            "char_length(trim(rate_source)) > 0", name="rate_source_present"
        ),
        CheckConstraint(
            "char_length(trim(conversion_purpose)) > 0",
            name="conversion_purpose_present",
        ),
        CheckConstraint(
            "(is_revaluation = false AND supersedes_snapshot_id IS NULL) OR (is_revaluation = true AND supersedes_snapshot_id IS NOT NULL)",
            name="revaluation_supersedes_consistent",
        ),
        Index(
            "uq_fxsnap_initial_once",
            "firm_id",
            "source_object_type",
            "source_object_id",
            "target_currency",
            "target_scope",
            unique=True,
            postgresql_where=text("is_revaluation = false"),
        ),
        Index(
            "uq_fxsnap_linear_supersession",
            "firm_id",
            "supersedes_snapshot_id",
            unique=True,
            postgresql_where=text("supersedes_snapshot_id IS NOT NULL"),
        ),
        Index(
            "ix_fxsnap_firm_source",
            "firm_id",
            "source_object_type",
            "source_object_id",
            "created_at",
        ),
        Index(
            "ix_fxsnap_firm_client",
            "firm_id",
            "client_id",
            "created_at",
        ),
    )

    firm_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    client_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    source_object_type: Mapped[str] = mapped_column(String(40), nullable=False)
    source_object_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False
    )
    original_amount: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    original_currency: Mapped[str] = mapped_column(String(3), nullable=False)
    target_currency: Mapped[str] = mapped_column(String(3), nullable=False)
    target_scope: Mapped[str] = mapped_column(String(32), nullable=False)
    fx_rate_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    applied_rate: Mapped[Decimal] = mapped_column(Numeric(24, 12), nullable=False)
    conversion_direction: Mapped[str] = mapped_column(String(16), nullable=False)
    rate_source: Mapped[str] = mapped_column(String(64), nullable=False)
    rate_type: Mapped[str] = mapped_column(String(32), nullable=False)
    rate_effective_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    converted_amount: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    conversion_purpose: Mapped[str] = mapped_column(String(64), nullable=False)
    is_revaluation: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false"
    )
    supersedes_snapshot_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    created_by_membership_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False
    )
