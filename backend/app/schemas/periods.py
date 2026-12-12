"""Pydantic v2 schemas for Financial Period Management (Domain B)."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

PeriodCloseStatus = Literal["open", "in_progress", "in_review", "closed", "reopened"]


class PeriodCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_id: uuid.UUID
    period_code: str = Field(min_length=2, max_length=32)
    period_name: str = Field(min_length=2, max_length=64)
    start_date: date
    end_date: date

    @model_validator(mode="after")
    def _validate_dates(self) -> PeriodCreateRequest:
        if self.end_date < self.start_date:
            raise ValueError("end_date must be >= start_date")
        return self


class PeriodUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    period_name: str | None = Field(default=None, min_length=2, max_length=64)
    close_status: Literal["open", "in_progress", "in_review"] | None = None
    close_progress_pct: Decimal | None = Field(
        default=None, ge=Decimal("0.00"), le=Decimal("100.00"), max_digits=5, decimal_places=2
    )
    version: int = Field(ge=1)


class PeriodCloseRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int = Field(ge=1)
    close_progress_pct: Decimal = Field(
        default=Decimal("100.00"),
        ge=Decimal("0.00"),
        le=Decimal("100.00"),
        max_digits=5,
        decimal_places=2,
    )


class PeriodReopenRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int = Field(ge=1)
    reopened_reason: str = Field(min_length=5, max_length=2000)


class PeriodResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)

    id: uuid.UUID
    firm_id: uuid.UUID
    client_id: uuid.UUID
    period_code: str
    period_name: str
    start_date: date
    end_date: date
    close_status: PeriodCloseStatus
    close_progress_pct: Decimal
    closed_by_membership_id: uuid.UUID | None
    closed_at: datetime | None
    reopened_reason: str | None
    version: int
    created_at: datetime
    updated_at: datetime
