"""Pydantic v2 schemas for Accounts & Financial Transactions (Domain C)."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.core.currencies import currency_minor_units, validate_currency_code

AccountType = Literal["asset", "liability", "equity", "revenue", "expense"]
NormalBalance = Literal["debit", "credit"]
MonetaryClassification = Literal[
    "monetary",
    "non_monetary_historical",
    "non_monetary_fair_value",
    "not_applicable",
    "unclassified",
]
FxTreatmentRole = Literal[
    "none",
    "realized_gain_loss",
    "unrealized_gain_loss",
    "oci_translation_reserve",
    "oci_fx_non_monetary",
    "fx_rounding_variance",
]
FinancialAccountKind = Literal[
    "bank",
    "credit_card",
    "payment_gateway",
    "ap_subledger",
    "ar_subledger",
    "payroll",
    "clearing",
]
TransactionSourceSystem = Literal[
    "bank_statement",
    "general_ledger",
    "ap_invoice",
    "settlement_report",
    "payroll",
    "manual_upload",
]
TransactionDirection = Literal["debit", "credit"]
TransactionStatus = Literal["imported", "posted", "reconciled", "reversed", "voided"]


class ChartOfAccountCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_id: uuid.UUID
    account_code: str = Field(min_length=1, max_length=40)
    account_name: str = Field(min_length=2, max_length=255)
    account_type: AccountType
    normal_balance: NormalBalance
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    parent_account_id: uuid.UUID | None = None
    monetary_classification: MonetaryClassification = "unclassified"
    fx_revalue_enabled: bool = False
    fx_treatment_role: FxTreatmentRole = "none"
    historical_rate_tracking: bool = False
    is_net_investment_item: bool = False

    @field_validator("currency")
    @classmethod
    def _validate_currency(cls, value: str) -> str:
        return validate_currency_code(value).code

    @model_validator(mode="after")
    def _validate_fx_classification(self) -> ChartOfAccountCreateRequest:
        if self.fx_revalue_enabled and self.monetary_classification != "monetary":
            raise ValueError("fx_revalue_enabled can only be true for monetary accounts")
        return self


class ChartOfAccountResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)

    id: uuid.UUID
    firm_id: uuid.UUID
    client_id: uuid.UUID
    account_code: str
    account_name: str
    account_type: AccountType
    normal_balance: NormalBalance
    currency: str
    parent_account_id: uuid.UUID | None
    is_active: bool
    monetary_classification: MonetaryClassification = "unclassified"
    fx_revalue_enabled: bool = False
    fx_treatment_role: FxTreatmentRole = "none"
    historical_rate_tracking: bool = False
    is_net_investment_item: bool = False
    created_at: datetime
    updated_at: datetime


class FinancialAccountCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_id: uuid.UUID
    gl_account_id: uuid.UUID
    account_name: str = Field(min_length=2, max_length=255)
    account_kind: FinancialAccountKind
    institution_name: str | None = Field(default=None, max_length=160)
    account_mask: str | None = Field(default=None, max_length=32)
    currency: str = Field(pattern=r"^[A-Z]{3}$")

    @field_validator("currency")
    @classmethod
    def _validate_currency(cls, value: str) -> str:
        return validate_currency_code(value).code


class FinancialAccountResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)

    id: uuid.UUID
    firm_id: uuid.UUID
    client_id: uuid.UUID
    gl_account_id: uuid.UUID
    account_name: str
    account_kind: FinancialAccountKind
    institution_name: str | None
    account_mask: str | None
    currency: str
    status: str
    last_reconciled_at: datetime | None
    created_at: datetime
    updated_at: datetime


class TransactionCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_id: uuid.UUID
    period_id: uuid.UUID
    financial_account_id: uuid.UUID
    source_system: TransactionSourceSystem
    external_transaction_ref: str = Field(min_length=1, max_length=160)
    idempotency_key: str = Field(min_length=4, max_length=160)
    transaction_date: date
    direction: TransactionDirection
    amount: Decimal = Field(gt=Decimal("0"), max_digits=18, decimal_places=4)
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    description: str = Field(min_length=1, max_length=2000)
    counterparty_name: str | None = Field(default=None, max_length=255)
    raw_payload_hash: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")

    @field_validator("currency")
    @classmethod
    def _validate_currency(cls, value: str) -> str:
        return validate_currency_code(value).code

    @model_validator(mode="after")
    def _validate_zero_minor_unit(self) -> TransactionCreateRequest:
        if currency_minor_units(self.currency) == 0 and (abs(self.amount) % Decimal("1")) != Decimal("0"):
            raise ValueError(f"Currency '{self.currency}' does not permit fractional minor units")
        return self


class TransactionUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    transaction_date: date | None = None
    direction: TransactionDirection | None = None
    amount: Decimal | None = Field(default=None, gt=Decimal("0"), max_digits=18, decimal_places=4)
    currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    description: str | None = Field(default=None, min_length=1, max_length=2000)
    counterparty_name: str | None = Field(default=None, max_length=255)

    @field_validator("currency")
    @classmethod
    def _validate_optional_currency(cls, value: str | None) -> str | None:
        if value is not None:
            return validate_currency_code(value).code
        return value

    @model_validator(mode="after")
    def _validate_zero_minor_unit(self) -> TransactionUpdateRequest:
        if (
            self.currency is not None
            and self.amount is not None
            and currency_minor_units(self.currency) == 0
            and (abs(self.amount) % Decimal("1")) != Decimal("0")
        ):
            raise ValueError(f"Currency '{self.currency}' does not permit fractional minor units")
        return self


class TransactionPostRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    gl_account_id: uuid.UUID | None = None
    counter_gl_account_id: uuid.UUID | None = None
    journal_batch_ref: str | None = Field(default=None, min_length=2, max_length=120)
    rate_source: str | None = Field(default=None, min_length=1, max_length=64)
    as_of: datetime | None = None
    allow_inverse: bool | None = None
    max_age_hours: int | None = Field(default=None, ge=1, le=8760)


class TransactionResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)

    id: uuid.UUID
    firm_id: uuid.UUID
    client_id: uuid.UUID
    period_id: uuid.UUID
    financial_account_id: uuid.UUID
    source_system: TransactionSourceSystem
    external_transaction_ref: str
    idempotency_key: str
    transaction_date: date
    posted_at: datetime | None
    direction: TransactionDirection
    amount: Decimal
    currency: str
    description: str
    counterparty_name: str | None
    status: TransactionStatus
    reverses_transaction_id: uuid.UUID | None
    raw_payload_hash: str
    created_at: datetime
