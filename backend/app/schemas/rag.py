"""Pydantic v2 contracts for Hybrid RAG knowledge indexing, ABAC, retrieval, and evaluation."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

RagSourceType = Literal[
    "invoice",
    "document",
    "vendor_customer",
    "accounting_policy",
    "reconciliation_case",
    "exception",
    "close_record",
    "audit_event",
]
PolicyCategory = Literal[
    "revenue_recognition",
    "expense_classification",
    "reconciliation_threshold",
    "close_procedure",
    "approval_matrix",
    "tax_compliance",
    "general",
]
PolicyStatus = Literal["draft", "active", "superseded", "archived"]
SensitivityLevel = Literal["standard", "restricted", "confidential"]
ClientAccessLevel = Literal["read", "investigate", "approve"]


class AccountingPolicyCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_id: uuid.UUID | None = None
    policy_code: str = Field(min_length=2, max_length=64)
    title: str = Field(min_length=2, max_length=255)
    category: PolicyCategory = "general"
    content_text: str = Field(min_length=10, max_length=50_000)
    effective_from: date | None = None
    effective_to: date | None = None
    version: int = Field(default=1, ge=1, le=1000)
    status: PolicyStatus = "active"
    sensitivity_level: SensitivityLevel = "standard"
    allowed_roles: list[str] = Field(default_factory=list, max_length=20)


class AccountingPolicyResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    firm_id: uuid.UUID
    client_id: uuid.UUID | None
    policy_code: str
    title: str
    category: str
    content_text: str
    effective_from: date | None
    effective_to: date | None
    version: int
    status: str
    sensitivity_level: str
    allowed_roles: list[str]
    created_by_membership_id: uuid.UUID | None
    created_at: datetime
    updated_at: datetime


class ClientAccessGrantRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    membership_id: uuid.UUID
    client_id: uuid.UUID
    access_level: ClientAccessLevel = "read"


class ClientAccessGrantResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    firm_id: uuid.UUID
    membership_id: uuid.UUID
    client_id: uuid.UUID
    access_level: str
    granted_by_membership_id: uuid.UUID | None
    created_at: datetime
    updated_at: datetime


class RagDocumentAccessUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sensitivity_level: SensitivityLevel
    allowed_roles: list[str] = Field(default_factory=list, max_length=20)
    allowed_membership_ids: list[uuid.UUID] = Field(default_factory=list, max_length=100)


class RagDocumentAccessResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    firm_id: uuid.UUID
    source_type: str
    source_id: uuid.UUID
    sensitivity_level: str
    allowed_roles: list[str]
    allowed_membership_ids: list[str]
    sync_status: str


class RagIndexSyncRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_types: list[RagSourceType] | None = None
    client_id: uuid.UUID | None = None
    force: bool = False


class RagIndexSyncResponse(BaseModel):
    indexed_count: int
    skipped_unchanged_count: int
    deleted_count: int
    chunk_count: int
    source_types_synced: list[str]


class RagDeleteSourceResponse(BaseModel):
    source_type: str
    source_id: uuid.UUID
    deleted: bool


class RagRetrieveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=2, max_length=2000)
    top_k: int | None = Field(default=None, ge=1, le=50)
    client_id: uuid.UUID | None = None
    period_id: uuid.UUID | None = None
    source_types: list[RagSourceType] | None = None
    min_confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    max_sensitivity: SensitivityLevel | None = None


class RagCitationResponse(BaseModel):
    citation_id: str
    chunk_id: uuid.UUID
    rag_document_id: uuid.UUID
    source_type: str
    source_id: uuid.UUID
    client_id: uuid.UUID | None
    period_id: uuid.UUID | None
    title: str
    chunk_index: int
    page_number: int | None
    excerpt: str
    sensitivity_level: str
    lexical_score: float
    dense_score: float
    rrf_score: float
    confidence_score: float
    metadata: dict[str, Any] = Field(default_factory=dict)


class RagRetrieveResponse(BaseModel):
    query_hash: str
    top_k: int
    min_confidence: float
    confidence_passed: bool
    top_score: float
    citations: list[RagCitationResponse]
    assembled_context: str
    injection_signals: list[str]
    latency_ms: int


class RagAnswerRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=2, max_length=2000)
    top_k: int | None = Field(default=None, ge=1, le=50)
    client_id: uuid.UUID | None = None
    period_id: uuid.UUID | None = None
    source_types: list[RagSourceType] | None = None
    min_confidence: float | None = Field(default=None, ge=0.0, le=1.0)


class RagAnswerResponse(BaseModel):
    insufficient_evidence: bool
    answer: str
    verified_facts: list[str]
    retrieved_evidence_citations: list[RagCitationResponse]
    model_hypotheses: list[str]
    provider_name: str
    model_name: str
    confidence_passed: bool
    top_score: float
    injection_signals: list[str]


class RagRetrievalEvalCase(BaseModel):
    model_config = ConfigDict(extra="forbid")

    case_id: str = Field(min_length=1, max_length=64)
    query: str = Field(min_length=2, max_length=2000)
    relevant_source_ids: list[uuid.UUID]
    client_id: uuid.UUID | None = None
    source_types: list[RagSourceType] | None = None
    min_confidence: float | None = Field(default=0.0, ge=0.0, le=1.0)


class RagRetrievalEvalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    k: int = Field(default=5, ge=1, le=20)
    cases: list[RagRetrievalEvalCase] = Field(min_length=1, max_length=100)


class RagRetrievalEvalCaseResult(BaseModel):
    case_id: str
    recall_at_k: float
    precision_at_k: float
    reciprocal_rank: float
    ndcg_at_k: float
    k: int


class RagRetrievalEvalResponse(BaseModel):
    case_count: int
    k: int
    mean_recall_at_k: float
    mean_precision_at_k: float
    mean_reciprocal_rank: float
    mean_ndcg_at_k: float
    cases: list[RagRetrievalEvalCaseResult]
