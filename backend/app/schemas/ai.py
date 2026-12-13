"""Pydantic v2 request and response schemas for Phase 5 AI Document Intelligence APIs."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

DocumentCategory = Literal[
    "bank_statement",
    "sales_invoice",
    "purchase_invoice",
    "credit_note",
    "debit_note",
    "receipt",
    "payroll",
    "expense_statement",
    "general_ledger_export",
    "payment_gateway_statement",
    "supporting_evidence",
]

ScanStatus = Literal["pending", "clean", "infected", "scan_unavailable", "failed"]

DocumentProcessingLifecycleStatus = Literal[
    "registered", "validated", "queued", "processing", "processed", "failed", "archived"
]

ExtractionStatus = Literal[
    "queued",
    "processing",
    "extracted",
    "validation_failed",
    "needs_review",
    "approved",
    "rejected",
    "failed",
]


class DocumentIngestResponse(BaseModel):
    """Sanitized document ingestion response (never reveals internal storage paths or KMS keys)."""

    model_config = ConfigDict(extra="forbid", from_attributes=True)

    id: uuid.UUID
    firm_id: uuid.UUID
    client_id: uuid.UUID
    period_id: uuid.UUID | None
    original_filename: str
    mime_type: str
    byte_size: int
    sha256_digest: str
    document_category: DocumentCategory
    scan_status: ScanStatus
    scan_detail: str | None
    processing_status: DocumentProcessingLifecycleStatus
    page_count: int | None
    legal_hold: bool
    uploaded_by_membership_id: uuid.UUID
    created_at: datetime


class DocumentProcessTriggerRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    execute_synchronously: bool = True


class BackgroundJobStatusResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)

    id: uuid.UUID
    firm_id: uuid.UUID
    job_type: str
    idempotency_key: str
    status: str
    attempt_count: int
    max_attempts: int
    error_summary: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class DocumentProcessTriggerResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    job: BackgroundJobStatusResponse
    idempotent_replay: bool
    extraction_run_id: uuid.UUID | None = None


class OcrResultResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)

    id: uuid.UUID
    firm_id: uuid.UUID
    document_id: uuid.UUID
    background_job_id: uuid.UUID | None
    provider_name: str
    provider_version: str
    status: str
    page_count: int
    average_confidence: Decimal | None
    raw_text_hash: str
    normalized_pages: list[dict[str, Any]]
    warnings: list[str]
    processing_ms: int
    created_at: datetime


class ExtractedFieldResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)

    id: uuid.UUID
    field_path: str
    field_label: str
    raw_value_text: str | None
    normalized_value_json: Any
    value_type: str
    currency: str | None
    page_number: int | None
    source_snippet: str | None
    bounding_box: dict[str, Any] | None
    extraction_method: str
    ocr_confidence: Decimal | None
    extraction_confidence: Decimal | None
    validation_status: str
    validation_message: str | None


class ExtractionCorrectionResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)

    id: uuid.UUID
    extraction_run_id: uuid.UUID
    extracted_field_id: uuid.UUID | None
    field_path: str
    original_value_json: Any
    corrected_value_json: Any
    correction_reason: str
    corrected_by_membership_id: uuid.UUID
    created_at: datetime


class ExtractionRunResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)

    id: uuid.UUID
    firm_id: uuid.UUID
    document_id: uuid.UUID
    ocr_result_id: uuid.UUID | None
    background_job_id: uuid.UUID | None
    document_category: str
    provider_name: str
    model_name: str
    model_version: str
    prompt_version: str
    schema_version: str
    extraction_method: str
    status: ExtractionStatus
    ocr_confidence: Decimal | None
    extraction_confidence: Decimal | None
    validation_passed: bool
    validation_summary: dict[str, Any]
    confidence_breakdown: dict[str, Any]
    extracted_payload: dict[str, Any]
    effective_payload: dict[str, Any]
    untrusted_input_isolated: bool
    requires_human_review: bool
    created_by_membership_id: uuid.UUID | None
    reviewed_by_membership_id: uuid.UUID | None
    reviewed_at: datetime | None
    review_notes: str | None
    version: int
    created_at: datetime
    updated_at: datetime


class ExtractionComparisonResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_id: uuid.UUID
    original_extracted_payload: dict[str, Any]
    effective_payload: dict[str, Any]
    corrections: list[ExtractionCorrectionResponse]
    fields: list[ExtractedFieldResponse]


class FieldCorrectionItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    field_path: str = Field(min_length=1, max_length=128)
    corrected_value: Any
    correction_reason: str = Field(min_length=3, max_length=2000)


class ExtractionCorrectionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int = Field(ge=1)
    corrections: list[FieldCorrectionItem] = Field(min_length=1, max_length=50)


class ExtractionReviewDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Literal["approved", "rejected"]
    version: int = Field(ge=1)
    review_notes: str | None = Field(default=None, max_length=2000)


class ExceptionIntelligenceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_id: uuid.UUID
    period_id: uuid.UUID | None = None
    exception_id: uuid.UUID | None = None


class ReconciliationAssistRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_id: uuid.UUID
    period_id: uuid.UUID
    max_date_lag_days: int = Field(default=5, ge=0, le=60)


class AiAnalysisResultResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)

    id: uuid.UUID
    firm_id: uuid.UUID
    client_id: uuid.UUID
    period_id: uuid.UUID | None
    analysis_kind: Literal["exception_intelligence", "reconciliation_assistance"]
    target_entity_type: str
    target_entity_id: uuid.UUID | None
    provider_name: str
    model_name: str
    prompt_version: str
    advisory_only: bool
    untrusted_input_isolated: bool
    deterministic_findings: list[dict[str, Any]]
    ai_hypotheses: list[dict[str, Any]]
    candidate_matches: list[dict[str, Any]]
    evidence_refs: list[dict[str, Any]]
    review_status: Literal["pending_review", "acknowledged", "dismissed"]
    created_by_membership_id: uuid.UUID | None
    reviewed_by_membership_id: uuid.UUID | None
    reviewed_at: datetime | None
    created_at: datetime


class AiAnalysisReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    review_status: Literal["acknowledged", "dismissed"]


class AiProviderStatusResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ocr_provider: str
    ocr_version: str
    av_enabled: bool
    model_provider: str
    model_configured: bool
    model_available: bool
    model_mode: str
    available_models: list[str]
    external_ai_allowed: bool
    detail: str
    firm_external_ai_authorized: bool = False
    active_data_recipient: str | None = None
    circuit_state: str = "closed"


class FirmAiPolicyResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    firm_id: uuid.UUID
    external_ai_enabled: bool
    approved_provider: str | None = None
    approved_model: str | None = None
    data_minimization_enabled: bool = True
    consent_notes: str | None = None
    authorized_by_membership_id: uuid.UUID | None = None
    authorized_at: str | None = None
    deployment_external_ai_allowed: bool
    active_provider: str
    active_provider_mode: str
    active_data_recipient: str | None = None


class FirmAiPolicyUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    external_ai_enabled: bool
    approved_provider: Literal["openai_compatible", "anthropic", "ollama", "disabled"] | None = None
    approved_model: str | None = Field(default=None, max_length=128)
    data_minimization_enabled: bool = True
    consent_notes: str | None = Field(default=None, max_length=1000)
