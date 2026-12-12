"""Pydantic v2 schemas for Accounts & Financial Transactions (Domain C)."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

AccountType = Literal["asset", "liability", "equity", "revenue", "expense"]
NormalBalance = Literal["debit", "credit"]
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


class TransactionUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    transaction_date: date | None = None
    direction: TransactionDirection | None = None
    amount: Decimal | None = Field(default=None, gt=Decimal("0"), max_digits=18, decimal_places=4)
    currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    description: str | None = Field(default=None, min_length=1, max_length=2000)
    counterparty_name: str | None = Field(default=None, max_length=255)


class TransactionPostRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    gl_account_id: uuid.UUID | None = None
    journal_batch_ref: str | None = Field(default=None, min_length=2, max_length=120)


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
