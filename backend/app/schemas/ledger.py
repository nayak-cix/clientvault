"""Pydantic v2 schemas for MC-02B Phase 2: entity FX policies, CoA classification, and functional-currency journals."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.core.currencies import validate_currency_code
from app.schemas.transactions import FxTreatmentRole, MonetaryClassification

RevaluationReversalPolicy = Literal["no_reversal_cumulative", "auto_reverse_next_period"]
RoundingPolicy = Literal["ROUND_HALF_UP", "ROUND_HALF_EVEN"]
IncomeExpenseTranslationMethod = Literal["transaction_date", "period_average"]
JournalEntryKind = Literal[
    "standard",
    "initial_recognition",
    "revaluation",
    "revaluation_reversal",
    "settlement",
    "realized_fx",
    "correction",
    "opening_balance",
]
JournalStatus = Literal["draft", "pending_approval", "posted", "reversed", "superseded"]
OciOrPnl = Literal["pnl", "oci", "equity", "none"]
ConversionDirection = Literal["direct", "inverse", "identity"]
RateType = Literal["spot", "closing", "average", "fixed_contract"]


class EntityFxPolicyUpsertRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_id: uuid.UUID | None = None
    allow_legacy_single_sided_posting: bool = True
    revaluation_reversal_policy: RevaluationReversalPolicy = "no_reversal_cumulative"
    non_monetary_fx_oci_enabled: bool = False
    spot_rate_max_age_hours: int | None = Field(default=72, ge=1, le=8760)
    closing_rate_max_age_hours: int | None = Field(default=24, ge=1, le=8760)
    preferred_rate_source: str | None = Field(default=None, min_length=1, max_length=64)
    allow_inverse_rates: bool = True
    allow_cross_currency_gl_posting: bool = True
    rounding_policy: RoundingPolicy = "ROUND_HALF_UP"
    max_rounding_residual_abs: Decimal | None = Field(
        default=None, ge=Decimal("0"), max_digits=18, decimal_places=4
    )
    require_revaluation_before_close: bool = False
    auto_post_requires_approval: bool = True
    income_expense_translation_method: IncomeExpenseTranslationMethod = "transaction_date"
    hyperinflation_flag: bool = False
    default_unrealized_fx_gl_account_id: uuid.UUID | None = None
    default_realized_fx_gl_account_id: uuid.UUID | None = None
    default_oci_translation_gl_account_id: uuid.UUID | None = None
    default_oci_non_monetary_gl_account_id: uuid.UUID | None = None
    default_rounding_gl_account_id: uuid.UUID | None = None
    change_reason: str = Field(min_length=5, max_length=500)

    @field_validator("preferred_rate_source", "change_reason")
    @classmethod
    def _strip_optional(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Field cannot be blank")
        return cleaned


class EntityFxPolicyResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID | None = None
    firm_id: uuid.UUID
    client_id: uuid.UUID | None = None
    scope: Literal["client_override", "firm_default", "system_default"] = "system_default"
    version: int = 1
    is_active: bool = True
    allow_legacy_single_sided_posting: bool = True
    revaluation_reversal_policy: RevaluationReversalPolicy = "no_reversal_cumulative"
    non_monetary_fx_oci_enabled: bool = False
    spot_rate_max_age_hours: int | None = 72
    closing_rate_max_age_hours: int | None = 24
    preferred_rate_source: str | None = None
    allow_inverse_rates: bool = True
    allow_cross_currency_gl_posting: bool = True
    rounding_policy: RoundingPolicy = "ROUND_HALF_UP"
    max_rounding_residual_abs: Decimal | None = None
    require_revaluation_before_close: bool = False
    auto_post_requires_approval: bool = True
    income_expense_translation_method: IncomeExpenseTranslationMethod = "transaction_date"
    hyperinflation_flag: bool = False
    default_unrealized_fx_gl_account_id: uuid.UUID | None = None
    default_realized_fx_gl_account_id: uuid.UUID | None = None
    default_oci_translation_gl_account_id: uuid.UUID | None = None
    default_oci_non_monetary_gl_account_id: uuid.UUID | None = None
    default_rounding_gl_account_id: uuid.UUID | None = None
    updated_by_membership_id: uuid.UUID | None = None
    updated_at: datetime | None = None


class ChartOfAccountClassificationUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    monetary_classification: MonetaryClassification
    fx_revalue_enabled: bool = False
    fx_treatment_role: FxTreatmentRole = "none"
    historical_rate_tracking: bool = False
    is_net_investment_item: bool = False
    change_reason: str = Field(min_length=5, max_length=500)

    @model_validator(mode="after")
    def _validate_monetary_rule(self) -> ChartOfAccountClassificationUpdateRequest:
        if self.fx_revalue_enabled and self.monetary_classification != "monetary":
            raise ValueError("fx_revalue_enabled can only be true when monetary_classification='monetary'")
        if self.is_net_investment_item and self.monetary_classification != "monetary":
            raise ValueError("is_net_investment_item requires monetary_classification='monetary'")
        return self


class JournalLineCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    gl_account_id: uuid.UUID
    transaction_id: uuid.UUID | None = None
    transaction_currency: str = Field(pattern=r"^[A-Z]{3}$")
    transaction_debit_amount: Decimal = Field(
        default=Decimal("0.0000"), ge=Decimal("0"), max_digits=18, decimal_places=4
    )
    transaction_credit_amount: Decimal = Field(
        default=Decimal("0.0000"), ge=Decimal("0"), max_digits=18, decimal_places=4
    )
    functional_debit_amount: Decimal = Field(
        default=Decimal("0.0000"), ge=Decimal("0"), max_digits=18, decimal_places=4
    )
    functional_credit_amount: Decimal = Field(
        default=Decimal("0.0000"), ge=Decimal("0"), max_digits=18, decimal_places=4
    )
    fx_rate_id: uuid.UUID | None = None
    applied_rate: Decimal | None = Field(
        default=None, gt=Decimal("0"), max_digits=24, decimal_places=12
    )
    conversion_direction: ConversionDirection | None = None
    rate_source: str | None = Field(default=None, min_length=1, max_length=64)
    rate_type: RateType | None = None
    rate_effective_at: datetime | None = None
    historical_fx_rate_id: uuid.UUID | None = None
    historical_applied_rate: Decimal | None = Field(
        default=None, gt=Decimal("0"), max_digits=24, decimal_places=12
    )
    fx_snapshot_id: uuid.UUID | None = None
    oci_or_pnl: OciOrPnl | None = None
    is_rounding_plug: bool = False

    @field_validator("transaction_currency")
    @classmethod
    def _validate_currency(cls, value: str) -> str:
        return validate_currency_code(value).code

    @model_validator(mode="after")
    def _validate_single_sided(self) -> JournalLineCreateRequest:
        tx_dr, tx_cr = self.transaction_debit_amount, self.transaction_credit_amount
        fn_dr, fn_cr = self.functional_debit_amount, self.functional_credit_amount
        if not ((tx_dr > 0 and tx_cr == 0) or (tx_cr > 0 and tx_dr == 0)):
            raise ValueError("Transaction amounts must be strictly single-sided (debit > 0 XOR credit > 0)")
        if not ((fn_dr > 0 and fn_cr == 0) or (fn_cr > 0 and fn_dr == 0)):
            raise ValueError("Functional amounts must be strictly single-sided (debit > 0 XOR credit > 0)")
        if (tx_dr > 0) != (fn_dr > 0):
            raise ValueError("Transaction and functional amounts must be on the same debit/credit side")
        return self


class JournalEntryCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_id: uuid.UUID
    period_id: uuid.UUID
    journal_ref: str = Field(min_length=2, max_length=120)
    idempotency_key: str = Field(min_length=4, max_length=160)
    entry_kind: JournalEntryKind = "standard"
    entry_date: date
    description: str = Field(min_length=3, max_length=2000)
    source_object_type: str | None = Field(default=None, max_length=40)
    source_object_id: uuid.UUID | None = None
    lines: list[JournalLineCreateRequest] = Field(min_length=2, max_length=500)


class LedgerEntryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    firm_id: uuid.UUID
    client_id: uuid.UUID
    period_id: uuid.UUID
    gl_account_id: uuid.UUID
    transaction_id: uuid.UUID | None
    journal_entry_id: uuid.UUID | None
    line_number: int | None
    journal_batch_ref: str
    entry_date: date
    debit_amount: Decimal
    credit_amount: Decimal
    currency: str
    transaction_currency: str | None
    transaction_debit_amount: Decimal | None
    transaction_credit_amount: Decimal | None
    functional_currency: str | None
    functional_debit_amount: Decimal | None
    functional_credit_amount: Decimal | None
    fx_rate_id: uuid.UUID | None
    applied_rate: Decimal | None
    conversion_direction: str | None
    rate_source: str | None
    rate_type: str | None
    rate_effective_at: datetime | None
    historical_fx_rate_id: uuid.UUID | None
    historical_applied_rate: Decimal | None
    fx_snapshot_id: uuid.UUID | None
    oci_or_pnl: str | None
    is_monetary_line: bool | None
    settlement_group_id: uuid.UUID | None
    is_legacy_single_sided: bool
    is_rounding_plug: bool
    status: str
    reverses_entry_id: uuid.UUID | None
    approved_by_membership_id: uuid.UUID | None
    created_at: datetime


class JournalEntryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    firm_id: uuid.UUID
    client_id: uuid.UUID
    period_id: uuid.UUID
    journal_ref: str
    idempotency_key: str
    entry_kind: str
    entry_date: date
    description: str
    functional_currency: str
    total_functional_debit: Decimal
    total_functional_credit: Decimal
    status: str
    requires_approval: bool
    is_legacy_single_sided: bool
    source_object_type: str | None
    source_object_id: uuid.UUID | None
    reverses_journal_entry_id: uuid.UUID | None
    supersedes_journal_entry_id: uuid.UUID | None
    created_by_membership_id: uuid.UUID
    approved_by_membership_id: uuid.UUID | None
    approval_rationale: str | None
    posted_at: datetime | None
    created_at: datetime
    updated_at: datetime
    lines: list[LedgerEntryResponse] = Field(default_factory=list)
