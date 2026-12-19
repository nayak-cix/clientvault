"""Pydantic v2 schemas for MC-02B Phases 3–7: initial recognition, revaluation, settlement, lifecycle, and presentation translation."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.core.currencies import validate_currency_code


# ---- Phase 3: Initial Recognition ----

class RecognitionLineInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    gl_account_id: uuid.UUID
    transaction_id: uuid.UUID | None = None
    transaction_currency: str = Field(pattern=r"^[A-Z]{3}$")
    debit_amount: Decimal = Field(
        default=Decimal("0.0000"), ge=Decimal("0"), max_digits=18, decimal_places=4
    )
    credit_amount: Decimal = Field(
        default=Decimal("0.0000"), ge=Decimal("0"), max_digits=18, decimal_places=4
    )
    oci_or_pnl: Literal["pnl", "oci", "equity", "none"] | None = None

    @field_validator("transaction_currency")
    @classmethod
    def _validate_iso(cls, value: str) -> str:
        return validate_currency_code(value).code

    @model_validator(mode="after")
    def _single_sided(self) -> RecognitionLineInput:
        if not ((self.debit_amount > 0 and self.credit_amount == 0) or (self.credit_amount > 0 and self.debit_amount == 0)):
            raise ValueError("Line must be strictly single-sided (debit > 0 XOR credit > 0)")
        return self


class InitialRecognitionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_id: uuid.UUID
    period_id: uuid.UUID
    journal_ref: str = Field(min_length=2, max_length=120)
    idempotency_key: str = Field(min_length=4, max_length=160)
    transaction_date: date
    description: str = Field(min_length=3, max_length=2000)
    rate_source: str | None = Field(default=None, min_length=1, max_length=64)
    rate_type: Literal["spot", "fixed_contract"] = "spot"
    as_of: datetime | None = None
    allow_inverse: bool | None = None
    max_age_hours: int | None = Field(default=None, ge=1, le=8760)
    source_object_type: str | None = Field(default=None, max_length=40)
    source_object_id: uuid.UUID | None = None
    lines: list[RecognitionLineInput] = Field(min_length=2, max_length=500)


# ---- Phase 6: Journal Lifecycle ----

class JournalSubmitRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    notes: str | None = Field(default=None, max_length=1000)


class JournalApproveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision_rationale: str = Field(min_length=5, max_length=2000)


class JournalReverseRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reversal_period_id: uuid.UUID | None = None
    reversal_date: date
    reversal_reason: str = Field(min_length=5, max_length=2000)
    idempotency_key: str = Field(min_length=4, max_length=160)
    entry_kind: Literal["revaluation_reversal", "correction"] = "correction"
    auto_post: bool = False


class JournalSupersedeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reversal_date: date
    reason: str = Field(min_length=5, max_length=2000)
    idempotency_key: str = Field(min_length=4, max_length=160)
    replacement: InitialRecognitionRequest


# ---- Phase 4: Period-End Revaluation ----

class FxRevaluationCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_id: uuid.UUID
    period_id: uuid.UUID
    valuation_date: date | None = None
    closing_rate_as_of: datetime | None = None
    rate_source: str | None = Field(default=None, min_length=1, max_length=64)
    max_age_hours: int | None = Field(default=None, ge=1, le=8760)
    idempotency_key: str = Field(min_length=4, max_length=160)
    description: str | None = Field(default=None, max_length=1000)


class FxRevaluationApproveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision_rationale: str = Field(min_length=5, max_length=2000)


class FxRevaluationReverseRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    next_period_id: uuid.UUID
    reversal_date: date | None = None
    idempotency_key: str = Field(min_length=4, max_length=160)
    reason: str = Field(default="Period-start auto-reversal of prior period-end FX revaluation", min_length=5, max_length=1000)


class FxRevaluationLineResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    firm_id: uuid.UUID
    revaluation_run_id: uuid.UUID
    client_id: uuid.UUID
    gl_account_id: uuid.UUID
    foreign_currency: str
    foreign_balance_signed: Decimal
    prior_carrying_functional: Decimal
    remeasured_functional: Decimal
    unrealized_fx_delta: Decimal
    oci_or_pnl: str
    fx_rate_id: uuid.UUID
    applied_rate: Decimal
    conversion_direction: str
    rate_source: str
    rate_effective_at: datetime
    created_at: datetime


class FxRevaluationRunResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    firm_id: uuid.UUID
    client_id: uuid.UUID
    period_id: uuid.UUID
    valuation_date: date
    closing_rate_as_of: datetime
    rate_source: str | None
    reversal_policy_applied: str
    idempotency_key: str
    functional_currency: str
    net_unrealized_fx_pnl: Decimal
    net_unrealized_fx_oci: Decimal
    status: str
    journal_entry_id: uuid.UUID | None
    reversal_journal_entry_id: uuid.UUID | None
    created_by_membership_id: uuid.UUID
    approved_by_membership_id: uuid.UUID | None
    posted_at: datetime | None
    created_at: datetime
    updated_at: datetime
    lines: list[FxRevaluationLineResponse] = Field(default_factory=list)


# ---- Phase 5: Realized FX Settlement Allocations ----

class SettlementAllocationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_id: uuid.UUID
    period_id: uuid.UUID
    origin_ledger_entry_id: uuid.UUID
    settlement_gl_account_id: uuid.UUID
    settlement_transaction_id: uuid.UUID | None = None
    settlement_date: date
    allocated_original_amount: Decimal = Field(
        gt=Decimal("0"), max_digits=18, decimal_places=4
    )
    rate_source: str | None = Field(default=None, min_length=1, max_length=64)
    rate_type: Literal["spot", "fixed_contract"] = "spot"
    as_of: datetime | None = None
    max_age_hours: int | None = Field(default=None, ge=1, le=8760)
    idempotency_key: str = Field(min_length=4, max_length=160)
    journal_ref: str = Field(min_length=2, max_length=120)
    description: str | None = Field(default=None, max_length=1000)


class SettlementAllocationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    firm_id: uuid.UUID
    client_id: uuid.UUID
    period_id: uuid.UUID
    idempotency_key: str
    origin_ledger_entry_id: uuid.UUID
    origin_transaction_id: uuid.UUID | None
    settlement_transaction_id: uuid.UUID | None
    settlement_journal_entry_id: uuid.UUID
    settlement_date: date
    original_currency: str
    functional_currency: str
    allocated_original_amount: Decimal
    carrying_basis_policy: str
    derecognized_carrying_functional: Decimal
    settlement_functional_amount: Decimal
    realized_fx_diff_functional: Decimal
    fx_rate_id: uuid.UUID | None
    settlement_applied_rate: Decimal
    conversion_direction: str
    rate_source: str | None
    rate_effective_at: datetime | None
    created_by_membership_id: uuid.UUID
    created_at: datetime


# ---- Phase 7: Functional-to-Presentation Currency Translation & Consolidation ----

class PresentationTranslationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_id: uuid.UUID
    period_id: uuid.UUID
    presentation_currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    as_of_date: date | None = None
    rate_source: str | None = Field(default=None, min_length=1, max_length=64)
    income_expense_method: Literal["transaction_date", "period_average"] | None = None
    max_age_hours: int | None = Field(default=None, ge=1, le=8760)
    idempotency_key: str = Field(min_length=4, max_length=160)

    @field_validator("presentation_currency")
    @classmethod
    def _validate_iso(cls, value: str | None) -> str | None:
        return validate_currency_code(value).code if value is not None else None


class ConsolidationTranslationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    entity_periods: list[dict[str, uuid.UUID]] = Field(min_length=1, max_length=100)
    presentation_currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    as_of_date: date | None = None
    rate_source: str | None = Field(default=None, min_length=1, max_length=64)
    income_expense_method: Literal["transaction_date", "period_average"] | None = None
    max_age_hours: int | None = Field(default=None, ge=1, le=8760)
    idempotency_key: str = Field(min_length=4, max_length=160)

    @field_validator("presentation_currency")
    @classmethod
    def _validate_iso(cls, value: str | None) -> str | None:
        return validate_currency_code(value).code if value is not None else None


class PresentationTranslationLineResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    firm_id: uuid.UUID
    translation_run_id: uuid.UUID
    client_id: uuid.UUID
    gl_account_id: uuid.UUID
    account_type: str
    functional_balance_signed: Decimal
    presentation_balance_signed: Decimal
    rate_basis: str
    applied_rate: Decimal
    fx_rate_id: uuid.UUID | None
    conversion_direction: str
    created_at: datetime


class PresentationTranslationRunResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    firm_id: uuid.UUID
    client_id: uuid.UUID
    period_id: uuid.UUID
    consolidation_batch_id: uuid.UUID | None
    idempotency_key: str
    as_of_date: date
    functional_currency: str
    presentation_currency: str
    income_expense_method: str
    closing_fx_rate_id: uuid.UUID | None
    closing_applied_rate: Decimal
    average_fx_rate_id: uuid.UUID | None
    average_applied_rate: Decimal | None
    total_assets_presentation: Decimal
    total_liabilities_presentation: Decimal
    total_equity_presentation: Decimal
    net_income_presentation: Decimal
    cta_oci_amount: Decimal
    rate_source: str | None
    created_by_membership_id: uuid.UUID
    created_at: datetime
    lines: list[PresentationTranslationLineResponse] = Field(default_factory=list)


class ConsolidationTranslationResponse(BaseModel):
    consolidation_batch_id: uuid.UUID
    presentation_currency: str
    participating_client_ids: list[uuid.UUID]
    total_assets_presentation: Decimal
    total_liabilities_presentation: Decimal
    total_equity_presentation: Decimal
    net_income_presentation: Decimal
    total_cta_oci_amount: Decimal
    entity_runs: list[PresentationTranslationRunResponse]
