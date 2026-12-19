"""Pydantic v2 schemas for firm-level multi-currency governance settings."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.currencies import validate_currency_code


class FirmCurrencySettingsResponse(BaseModel):
    firm_id: uuid.UUID
    firm_code: str
    firm_name: str
    base_currency: str
    currency_minor_units: int
    currency_display_name: str
    status: str
    has_existing_clients: bool
    has_posted_transactions: bool
    has_ledger_entries: bool
    has_fx_translation_snapshots: bool
    updated_at: datetime


class FirmBaseCurrencyUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    base_currency: str = Field(pattern=r"^[A-Z]{3}$")
    change_reason: str = Field(min_length=5, max_length=500)
    confirm_existing_financial_records: bool = False

    @field_validator("base_currency")
    @classmethod
    def _validate_base_currency(cls, value: str) -> str:
        return validate_currency_code(value).code

    @field_validator("change_reason")
    @classmethod
    def _clean_reason(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 5:
            raise ValueError("change_reason must be at least 5 non-whitespace characters")
        return cleaned


class FirmBaseCurrencyUpdateResponse(BaseModel):
    settings: FirmCurrencySettingsResponse
    previous_base_currency: str
    new_base_currency: str
    historical_records_preserved: bool = True
    policy_note: str
