"""Pydantic v2 schemas for Reconciliation Foundation (Domain F)."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.core.currencies import currency_minor_units, validate_currency_code

ReconciliationRunStatus = Literal["queued", "running", "completed", "failed"]
ReconciliationMatchStatus = Literal["matched", "unmatched", "partially_matched"]


class ReconciliationRunCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_id: uuid.UUID
    period_id: uuid.UUID
    financial_account_id: uuid.UUID
    idempotency_key: str = Field(min_length=4, max_length=160)
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    total_source_amount: Decimal = Field(
        default=Decimal("0.0000"), max_digits=18, decimal_places=4
    )
    total_ledger_amount: Decimal = Field(
        default=Decimal("0.0000"), max_digits=18, decimal_places=4
    )

    @field_validator("currency")
    @classmethod
    def _validate_currency(cls, value: str) -> str:
        return validate_currency_code(value).code

    @model_validator(mode="after")
    def _validate_zero_minor_unit(self) -> ReconciliationRunCreateRequest:
        if currency_minor_units(self.currency) == 0:
            if (abs(self.total_source_amount) % Decimal("1")) != Decimal("0") or (
                abs(self.total_ledger_amount) % Decimal("1")
            ) != Decimal("0"):
                raise ValueError(f"Currency '{self.currency}' does not permit fractional minor units")
        return self


class ReconciliationRunStatusRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_status: ReconciliationRunStatus
    version: int = Field(ge=1)


class ReconciliationMatchCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_transaction_id: uuid.UUID | None = None
    ledger_entry_id: uuid.UUID | None = None
    match_status: ReconciliationMatchStatus
    matched_amount: Decimal = Field(
        ge=Decimal("0"), max_digits=18, decimal_places=4
    )
    variance_amount: Decimal = Field(
        default=Decimal("0.0000"), max_digits=18, decimal_places=4
    )
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    matching_rationale: str = Field(min_length=2, max_length=2000)

    @field_validator("currency")
    @classmethod
    def _validate_currency(cls, value: str) -> str:
        return validate_currency_code(value).code

    @model_validator(mode="after")
    def _validate_side(self) -> ReconciliationMatchCreateRequest:
        if self.source_transaction_id is None and self.ledger_entry_id is None:
            raise ValueError(
                "At least one of source_transaction_id or ledger_entry_id is required"
            )
        if currency_minor_units(self.currency) == 0:
            if (abs(self.matched_amount) % Decimal("1")) != Decimal("0") or (
                abs(self.variance_amount) % Decimal("1")
            ) != Decimal("0"):
                raise ValueError(f"Currency '{self.currency}' does not permit fractional minor units")
        return self


class ReconciliationRunResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)

    id: uuid.UUID
    firm_id: uuid.UUID
    client_id: uuid.UUID
    period_id: uuid.UUID
    financial_account_id: uuid.UUID
    idempotency_key: str
    run_status: ReconciliationRunStatus
    initiated_by_membership_id: uuid.UUID | None
    total_source_amount: Decimal
    total_ledger_amount: Decimal
    net_variance_amount: Decimal
    currency: str
    started_at: datetime | None
    completed_at: datetime | None
    version: int
    created_at: datetime
    updated_at: datetime


class ReconciliationMatchResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)

    id: uuid.UUID
    firm_id: uuid.UUID
    reconciliation_run_id: uuid.UUID
    client_id: uuid.UUID
    period_id: uuid.UUID
    source_transaction_id: uuid.UUID | None
    ledger_entry_id: uuid.UUID | None
    match_status: ReconciliationMatchStatus
    matched_amount: Decimal
    variance_amount: Decimal
    currency: str
    matching_rationale: str
    created_at: datetime
