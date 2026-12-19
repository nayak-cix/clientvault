"""Pydantic v2 schemas for FX rates, explicit conversion, and immutable translation snapshots."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.core.currencies import validate_currency_code, validate_monetary_precision

FxRateType = Literal["spot", "closing", "average", "fixed_contract"]
FxTargetScope = Literal["client_functional", "firm_reporting", "ad_hoc"]
FxSourceObjectType = Literal[
    "transaction",
    "exception",
    "reconciliation_run",
    "accounting_period",
    "financial_amount",
]
FxConversionDirection = Literal["direct", "inverse"]


class FxRateCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    from_currency: str = Field(pattern=r"^[A-Z]{3}$")
    to_currency: str = Field(pattern=r"^[A-Z]{3}$")
    exchange_rate: Decimal = Field(gt=Decimal("0"), max_digits=24, decimal_places=8)
    rate_source: str = Field(min_length=1, max_length=64)
    rate_type: FxRateType = "spot"
    effective_at: datetime
    notes: str | None = Field(default=None, max_length=500)

    @field_validator("from_currency", "to_currency")
    @classmethod
    def _validate_iso(cls, value: str) -> str:
        return validate_currency_code(value).code

    @field_validator("rate_source")
    @classmethod
    def _clean_source(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("rate_source must not be empty")
        return cleaned

    @model_validator(mode="after")
    def _distinct_and_finite(self) -> "FxRateCreateRequest":
        if self.from_currency == self.to_currency:
            raise ValueError("from_currency and to_currency must be distinct")
        if not self.exchange_rate.is_finite() or self.exchange_rate <= 0:
            raise ValueError("exchange_rate must be positive and finite")
        return self


class FxRateResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    firm_id: uuid.UUID
    from_currency: str
    to_currency: str
    exchange_rate: Decimal
    rate_source: str
    rate_type: str
    effective_at: datetime
    created_by_membership_id: uuid.UUID
    notes: str | None
    created_at: datetime


class FxConvertRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    amount: Decimal
    from_currency: str = Field(pattern=r"^[A-Z]{3}$")
    to_currency: str = Field(pattern=r"^[A-Z]{3}$")
    as_of: datetime | None = None
    rate_source: str | None = Field(default=None, min_length=1, max_length=64)
    rate_type: FxRateType | None = None
    allow_inverse: bool = True
    max_age_hours: int | None = Field(default=None, ge=1, le=8760)

    @field_validator("from_currency", "to_currency")
    @classmethod
    def _validate_iso(cls, value: str) -> str:
        return validate_currency_code(value).code

    @model_validator(mode="after")
    def _check_amount(self) -> "FxConvertRequest":
        self.amount = validate_monetary_precision(
            self.amount, self.from_currency, field_name="amount"
        )
        return self


class FxConversionResultResponse(BaseModel):
    original_amount: Decimal
    original_currency: str
    target_currency: str
    target_minor_units: int
    converted_amount: Decimal
    applied_rate: Decimal
    conversion_direction: Literal["direct", "inverse", "identity"]
    fx_rate_id: uuid.UUID | None
    rate_source: str | None
    rate_type: str | None
    rate_effective_at: datetime | None
    rounding_policy: str = "ROUND_HALF_UP"


class FxSnapshotCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_id: uuid.UUID | None = None
    source_object_type: FxSourceObjectType
    source_object_id: uuid.UUID
    original_amount: Decimal | None = None
    original_currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    target_currency: str = Field(pattern=r"^[A-Z]{3}$")
    target_scope: FxTargetScope = "client_functional"
    as_of: datetime | None = None
    rate_source: str | None = Field(default=None, min_length=1, max_length=64)
    rate_type: FxRateType | None = None
    allow_inverse: bool = True
    max_age_hours: int | None = Field(default=None, ge=1, le=8760)
    conversion_purpose: str = Field(default="reporting", min_length=1, max_length=64)
    is_revaluation: bool = False
    supersedes_snapshot_id: uuid.UUID | None = None

    @field_validator("original_currency")
    @classmethod
    def _validate_orig_iso(cls, value: str | None) -> str | None:
        return validate_currency_code(value).code if value is not None else None

    @field_validator("target_currency")
    @classmethod
    def _validate_target_iso(cls, value: str) -> str:
        return validate_currency_code(value).code

    @model_validator(mode="after")
    def _validate_inputs(self) -> "FxSnapshotCreateRequest":
        if self.original_amount is not None and self.original_currency is not None:
            self.original_amount = validate_monetary_precision(
                self.original_amount,
                self.original_currency,
                field_name="original_amount",
            )
        if self.source_object_type == "financial_amount":
            if self.original_amount is None or self.original_currency is None:
                raise ValueError(
                    "original_amount and original_currency are required for source_object_type='financial_amount'"
                )
        if self.is_revaluation and self.supersedes_snapshot_id is None:
            raise ValueError(
                "supersedes_snapshot_id is required when is_revaluation=true"
            )
        if not self.is_revaluation and self.supersedes_snapshot_id is not None:
            raise ValueError(
                "supersedes_snapshot_id is only allowed when is_revaluation=true"
            )
        return self


class FxTranslationSnapshotResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    firm_id: uuid.UUID
    client_id: uuid.UUID | None
    source_object_type: str
    source_object_id: uuid.UUID
    original_amount: Decimal
    original_currency: str
    target_currency: str
    target_scope: str
    fx_rate_id: uuid.UUID
    applied_rate: Decimal
    conversion_direction: str
    rate_source: str
    rate_type: str
    rate_effective_at: datetime
    converted_amount: Decimal
    conversion_purpose: str
    is_revaluation: bool
    supersedes_snapshot_id: uuid.UUID | None
    created_by_membership_id: uuid.UUID
    created_at: datetime


class FxScopeChainLeg(BaseModel):
    from_currency: str
    to_currency: str
    scope: str
    input_amount: Decimal
    output_amount: Decimal | None
    status: Literal["identity", "translated", "untranslated"]
    conversion_direction: Literal["identity", "direct", "inverse"] | None = None
    fx_rate_id: uuid.UUID | None = None
    applied_rate: Decimal | None = None
    rate_source: str | None = None
    rate_type: str | None = None
    rate_effective_at: datetime | None = None
    reason: str | None = None


class FxScopeTranslationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_id: uuid.UUID
    amount: Decimal
    transaction_currency: str = Field(pattern=r"^[A-Z]{3}$")
    as_of: datetime | None = None
    rate_source: str | None = Field(default=None, min_length=1, max_length=64)
    rate_type: FxRateType | None = None
    allow_inverse: bool = True
    max_age_hours: int | None = Field(default=None, ge=1, le=8760)
    include_firm_reporting: bool = True

    @field_validator("transaction_currency")
    @classmethod
    def _validate_iso(cls, value: str) -> str:
        return validate_currency_code(value).code

    @model_validator(mode="after")
    def _check_amount(self) -> "FxScopeTranslationRequest":
        self.amount = validate_monetary_precision(
            self.amount, self.transaction_currency, field_name="amount"
        )
        return self


class FxScopeTranslationResponse(BaseModel):
    client_id: uuid.UUID
    transaction_currency: str
    client_functional_currency: str
    firm_reporting_currency: str
    original_amount: Decimal
    client_functional_amount: Decimal | None
    firm_reporting_amount: Decimal | None
    status: Literal["translated", "untranslated"]
    untranslated_reason: str | None = None
    legs: list[FxScopeChainLeg]
