"""Pydantic v2 schemas for Client Management (Domain A)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.currencies import validate_currency_code

ClientLifecycleStatus = Literal["active", "onboarding", "inactive", "archived"]
ClientMutableStatus = Literal["active", "onboarding", "inactive"]


class ClientCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_code: str = Field(min_length=2, max_length=64)
    legal_name: str = Field(min_length=2, max_length=255)
    sector: str | None = Field(default=None, max_length=120)
    registration_ref: str | None = Field(default=None, max_length=120)
    functional_currency: str = Field(pattern=r"^[A-Z]{3}$")
    status: Literal["active", "onboarding"] = "active"

    @field_validator("functional_currency")
    @classmethod
    def _validate_currency(cls, value: str) -> str:
        return validate_currency_code(value).code

    @field_validator("client_code", "legal_name")
    @classmethod
    def _strip_required(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Field cannot be blank")
        return cleaned


class ClientUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    legal_name: str | None = Field(default=None, min_length=2, max_length=255)
    sector: str | None = Field(default=None, max_length=120)
    registration_ref: str | None = Field(default=None, max_length=120)
    functional_currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    status: ClientMutableStatus | None = None

    @field_validator("functional_currency")
    @classmethod
    def _validate_optional_currency(cls, value: str | None) -> str | None:
        if value is not None:
            return validate_currency_code(value).code
        return value


class ClientResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)

    id: uuid.UUID
    firm_id: uuid.UUID
    client_code: str
    legal_name: str
    sector: str | None
    registration_ref: str | None
    functional_currency: str
    status: ClientLifecycleStatus
    created_at: datetime
    updated_at: datetime


class ClientOperationalStatusResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_id: uuid.UUID
    client_code: str
    legal_name: str
    status: ClientLifecycleStatus
    functional_currency: str
    active_periods_count: int
    closed_periods_count: int
    open_exceptions_count: int
    transactions_count: int
    last_reconciled_at: datetime | None
