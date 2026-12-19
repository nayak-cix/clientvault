"""Strict Pydantic v2 input/output contracts for all centrally governed Phase 2 financial tools."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.exceptions import ExceptionSeverity, ExceptionStatus
from app.schemas.rag import RagSourceType, SensitivityLevel


class _StrictToolModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ---------------------------------------------------------------------------
# 1. Financial Data Tools (Read-Only)
# ---------------------------------------------------------------------------
class GetInvoiceDetailsInput(_StrictToolModel):
    document_id: uuid.UUID | None = None
    extraction_run_id: uuid.UUID | None = None
    invoice_number: str | None = Field(default=None, min_length=1, max_length=128)


class GetInvoiceDetailsOutput(_StrictToolModel):
    extraction_run_id: uuid.UUID
    document_id: uuid.UUID
    client_id: uuid.UUID
    document_category: str
    status: str
    validation_passed: bool
    effective_payload: dict[str, Any]
    validation_summary: dict[str, Any]
    correction_count: int


class GetVendorInformationInput(_StrictToolModel):
    client_id: uuid.UUID
    vendor_name: str = Field(min_length=1, max_length=255)
    limit: int = Field(default=20, ge=1, le=100)


class GetVendorInformationOutput(_StrictToolModel):
    client_id: uuid.UUID
    vendor_name: str
    transaction_count: int
    currencies: list[str]
    totals_by_currency: dict[str, str]
    aggregate_amount: str | None = None
    latest_transaction_date: date | None
    transaction_ids: list[uuid.UUID] = Field(default_factory=list)
    sample_references: list[str]
    invoice_run_ids: list[uuid.UUID]


class GetTransactionRecordsInput(_StrictToolModel):
    client_id: uuid.UUID | None = None
    period_id: uuid.UUID | None = None
    financial_account_id: uuid.UUID | None = None
    status: Literal["imported", "posted", "reconciled", "reversed", "voided"] | None = None
    limit: int = Field(default=25, ge=1, le=100)


class GetTransactionRecordsOutput(_StrictToolModel):
    total_returned: int
    transactions: list[dict[str, Any]]


class GetClientFinancialSummaryInput(_StrictToolModel):
    client_id: uuid.UUID


class GetClientFinancialSummaryOutput(_StrictToolModel):
    client_id: uuid.UUID
    client_code: str
    legal_name: str
    functional_currency: str
    status: str
    operational_counts: dict[str, int]
    open_exceptions_count: int
    open_exception_impact_by_currency: dict[str, str]
    total_open_exception_impact: str | None = None
    latest_periods: list[dict[str, Any]]


class GetHistoricalReconciliationRecordsInput(_StrictToolModel):
    client_id: uuid.UUID | None = None
    period_id: uuid.UUID | None = None
    limit: int = Field(default=20, ge=1, le=100)


class GetHistoricalReconciliationRecordsOutput(_StrictToolModel):
    runs: list[dict[str, Any]]


# ---------------------------------------------------------------------------
# 2. Reconciliation Tools
# ---------------------------------------------------------------------------
class ExecuteReconciliationInput(_StrictToolModel):
    client_id: uuid.UUID
    period_id: uuid.UUID
    financial_account_id: uuid.UUID
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    total_source_amount: Decimal = Field(
        default=Decimal("0.0000"), max_digits=18, decimal_places=4
    )
    total_ledger_amount: Decimal = Field(
        default=Decimal("0.0000"), max_digits=18, decimal_places=4
    )
    run_idempotency_key: str = Field(min_length=4, max_length=160)


class ExecuteReconciliationOutput(_StrictToolModel):
    reconciliation_run_id: uuid.UUID
    run_status: str
    net_variance_amount: str
    currency: str
    idempotent_replay: bool


class GetReconciliationResultsInput(_StrictToolModel):
    reconciliation_run_id: uuid.UUID


class GetReconciliationResultsOutput(_StrictToolModel):
    run: dict[str, Any]
    matches: list[dict[str, Any]]


class IdentifyUnmatchedTransactionsInput(_StrictToolModel):
    client_id: uuid.UUID
    period_id: uuid.UUID
    max_date_lag_days: int = Field(default=5, ge=0, le=30)


class IdentifyUnmatchedTransactionsOutput(_StrictToolModel):
    client_id: uuid.UUID
    period_id: uuid.UUID
    unmatched_transaction_ids: list[uuid.UUID]
    candidate_suggestions: list[dict[str, Any]]


class GetDiscrepancyDetailsInput(_StrictToolModel):
    reconciliation_run_id: uuid.UUID | None = None
    exception_id: uuid.UUID | None = None


class GetDiscrepancyDetailsOutput(_StrictToolModel):
    reconciliation_run: dict[str, Any] | None
    discrepancy_matches: list[dict[str, Any]]
    linked_exceptions: list[dict[str, Any]]


# ---------------------------------------------------------------------------
# 3. Document Intelligence Tools
# ---------------------------------------------------------------------------
class ExtractDocumentInformationInput(_StrictToolModel):
    document_id: uuid.UUID
    execute_synchronously: bool = True


class ExtractDocumentInformationOutput(_StrictToolModel):
    document_id: uuid.UUID
    job_id: uuid.UUID
    job_status: str
    extraction_run_id: uuid.UUID | None
    idempotent_replay: bool


class ValidateExtractedFinancialFieldsInput(_StrictToolModel):
    extraction_run_id: uuid.UUID


class ValidateExtractedFinancialFieldsOutput(_StrictToolModel):
    extraction_run_id: uuid.UUID
    document_id: uuid.UUID
    validation_passed: bool
    status: str
    ocr_confidence: str | None
    extraction_confidence: str | None
    findings: list[dict[str, Any]]


class GetDocumentMetadataInput(_StrictToolModel):
    document_id: uuid.UUID


class GetDocumentMetadataOutput(_StrictToolModel):
    document: dict[str, Any]
    latest_ocr: dict[str, Any] | None


# ---------------------------------------------------------------------------
# 4. Exception Management Tools
# ---------------------------------------------------------------------------
class CreateExceptionInvestigationInput(_StrictToolModel):
    client_id: uuid.UUID
    period_id: uuid.UUID | None = None
    exception_id: uuid.UUID | None = None
    notes: str | None = Field(default=None, max_length=2000)


class CreateExceptionInvestigationOutput(_StrictToolModel):
    analysis_id: uuid.UUID
    advisory_only: bool
    untrusted_input_isolated: bool
    deterministic_findings: list[dict[str, Any]]
    ai_hypotheses: list[dict[str, Any]]
    evidence_refs: list[dict[str, Any]]


class GetExceptionHistoryInput(_StrictToolModel):
    exception_id: uuid.UUID


class GetExceptionHistoryOutput(_StrictToolModel):
    exception: dict[str, Any]
    activity: list[dict[str, Any]]


class UpdateInvestigationStatusInput(_StrictToolModel):
    exception_id: uuid.UUID
    target_status: ExceptionStatus
    version: int = Field(ge=1)
    resolution_notes: str | None = Field(default=None, max_length=4000)
    severity: ExceptionSeverity | None = None


class UpdateInvestigationStatusOutput(_StrictToolModel):
    exception_id: uuid.UUID
    status: str
    version: int
    updated_at: datetime


class GenerateResolutionRecommendationsInput(_StrictToolModel):
    exception_id: uuid.UUID
    include_policy_citations: bool = True


class GenerateResolutionRecommendationsOutput(_StrictToolModel):
    exception_id: uuid.UUID
    verified_facts: list[str]
    retrieved_citations: list[dict[str, Any]]
    recommended_actions: list[dict[str, Any]]
    requires_human_approval: bool = True


# ---------------------------------------------------------------------------
# 5. Workflow & HITL Tools
# ---------------------------------------------------------------------------
class RequestHumanApprovalInput(_StrictToolModel):
    target_tool_name: str = Field(min_length=2, max_length=80)
    target_tool_version: str | None = Field(default=None, max_length=32)
    target_arguments: dict[str, Any]
    rationale: str = Field(min_length=5, max_length=4000)
    evidence_refs: list[dict[str, Any]] = Field(default_factory=list, max_length=50)
    client_id: uuid.UUID | None = None


class RequestHumanApprovalOutput(_StrictToolModel):
    approval_request_id: uuid.UUID
    status: str
    target_tool_name: str
    target_tool_version: str
    request_hash: str


class SubmitApprovedActionInput(_StrictToolModel):
    approval_request_id: uuid.UUID


class SubmitApprovedActionOutput(_StrictToolModel):
    approval_request_id: uuid.UUID
    approval_status: str
    executed_tool_name: str
    tool_execution_id: uuid.UUID
    outcome: dict[str, Any]


class RecordWorkflowExecutionResultsInput(_StrictToolModel):
    entity_type: Literal["exception", "reconciliation_run", "accounting_period", "client"]
    entity_id: uuid.UUID
    summary: str = Field(min_length=3, max_length=4000)
    outcome_status: Literal["completed", "awaiting_review", "blocked", "failed"]
    evidence_refs: list[dict[str, Any]] = Field(default_factory=list, max_length=50)
    add_exception_note: bool = False


class RecordWorkflowExecutionResultsOutput(_StrictToolModel):
    recorded: bool
    audit_event_id: uuid.UUID
    entity_type: str
    entity_id: uuid.UUID
    outcome_status: str


# ---------------------------------------------------------------------------
# 6. Phase 1 RAG Integration Tool
# ---------------------------------------------------------------------------
class RetrieveFinancialKnowledgeInput(_StrictToolModel):
    query: str = Field(min_length=2, max_length=2000)
    top_k: int = Field(default=5, ge=1, le=20)
    client_id: uuid.UUID | None = None
    period_id: uuid.UUID | None = None
    source_types: list[RagSourceType] | None = None
    min_confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    max_sensitivity: SensitivityLevel | None = None


class RetrieveFinancialKnowledgeOutput(_StrictToolModel):
    confidence_passed: bool
    top_score: float
    citations: list[dict[str, Any]]
    injection_signals: list[str]
