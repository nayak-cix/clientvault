"""Pydantic v2 schemas for Exception Management (Domain E)."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.core.currencies import currency_minor_units, validate_currency_code

ExceptionClassification = Literal["system_anomaly", "confirmed_error", "false_positive"]
ExceptionSeverity = Literal["low", "medium", "high", "critical"]
ExceptionMateriality = Literal["standard", "material"]
ExceptionStatus = Literal[
    "open",
    "evidence_requested",
    "reviewed",
    "approved",
    "escalated",
    "resolved",
    "dismissed",
]


class ExceptionCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_id: uuid.UUID
    period_id: uuid.UUID
    financial_account_id: uuid.UUID | None = None
    reconciliation_match_id: uuid.UUID | None = None
    transaction_id: uuid.UUID | None = None
    exception_ref: str = Field(min_length=2, max_length=40)
    title: str = Field(min_length=2, max_length=255)
    flagged_reason: str = Field(min_length=2, max_length=4000)
    required_action: str = Field(min_length=2, max_length=4000)
    classification: ExceptionClassification = "system_anomaly"
    severity: ExceptionSeverity
    materiality: ExceptionMateriality = "standard"
    impact_amount: Decimal = Field(ge=Decimal("0"), max_digits=18, decimal_places=4)
    currency: str = Field(pattern=r"^[A-Z]{3}$")

    @field_validator("currency")
    @classmethod
    def _validate_currency(cls, value: str) -> str:
        return validate_currency_code(value).code

    @model_validator(mode="after")
    def _validate_zero_minor_unit(self) -> ExceptionCreateRequest:
        if currency_minor_units(self.currency) == 0 and (abs(self.impact_amount) % Decimal("1")) != Decimal("0"):
            raise ValueError(f"Currency '{self.currency}' does not permit fractional minor units")
        return self


class ExceptionUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, min_length=2, max_length=255)
    flagged_reason: str | None = Field(default=None, min_length=2, max_length=4000)
    required_action: str | None = Field(default=None, min_length=2, max_length=4000)
    classification: ExceptionClassification | None = None
    severity: ExceptionSeverity | None = None
    materiality: ExceptionMateriality | None = None
    version: int = Field(ge=1)


class ExceptionAssignRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    assignee_membership_id: uuid.UUID | None
    reason: str | None = Field(default=None, max_length=1000)
    version: int = Field(ge=1)


class ExceptionTransitionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_status: ExceptionStatus
    resolution_notes: str | None = Field(default=None, max_length=4000)
    version: int = Field(ge=1)


class ExceptionNoteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    body: str = Field(min_length=1, max_length=4000)


class ExceptionResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)

    id: uuid.UUID
    firm_id: uuid.UUID
    client_id: uuid.UUID
    period_id: uuid.UUID
    financial_account_id: uuid.UUID | None
    reconciliation_match_id: uuid.UUID | None
    transaction_id: uuid.UUID | None
    exception_ref: str
    title: str
    flagged_reason: str
    required_action: str
    classification: ExceptionClassification
    severity: ExceptionSeverity
    materiality: ExceptionMateriality
    impact_amount: Decimal
    currency: str
    status: ExceptionStatus
    assignee_membership_id: uuid.UUID | None
    ageing_started_at: datetime
    version: int
    created_at: datetime
    updated_at: datetime


class ExceptionActivityItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    activity_type: Literal["assignment", "note", "evidence", "audit"]
    occurred_at: datetime
    actor_membership_id: uuid.UUID | None
    summary: str
    metadata: dict = Field(default_factory=dict)


class ExceptionActivityResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    exception_id: uuid.UUID
    items: list[ExceptionActivityItem]
