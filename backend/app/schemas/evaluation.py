"""Phase 4 typed Pydantic v2 schemas for LLM Evaluation & Observability endpoints."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

EvalDimension = Literal["extraction", "rag", "tool_calling", "agent"]
GradingMode = Literal["deterministic", "hybrid"]
TraceOperationType = Literal[
    "extraction",
    "rag_retrieval",
    "tool_execution",
    "agent_step",
    "agent_workflow",
    "analysis",
    "evaluation",
]
TraceStatus = Literal[
    "succeeded",
    "failed",
    "rejected",
    "timed_out",
    "pending_approval",
    "fallback",
]


class EvaluationCaseCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    case_key: str = Field(min_length=2, max_length=128)
    title: str = Field(min_length=2, max_length=200)
    input_payload: dict[str, Any] = Field(default_factory=dict)
    expected_output: dict[str, Any] = Field(default_factory=dict)
    grading_mode: GradingMode = "deterministic"
    tags: list[str] = Field(default_factory=list)


class EvaluationDatasetCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dataset_key: str = Field(min_length=2, max_length=128)
    dimension: EvalDimension
    title: str = Field(min_length=2, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    metadata_json: dict[str, Any] = Field(default_factory=dict)
    cases: list[EvaluationCaseCreateRequest] = Field(default_factory=list)


class EvaluationDatasetSeedRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dimension: EvalDimension
    dataset_key: str | None = Field(default=None, min_length=2, max_length=128)


class EvaluationCaseResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    firm_id: uuid.UUID
    dataset_id: uuid.UUID
    case_key: str
    dimension: str
    title: str
    input_payload: dict[str, Any]
    expected_output: dict[str, Any]
    grading_mode: str
    tags: list[str]
    created_at: datetime


class EvaluationDatasetResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    firm_id: uuid.UUID
    dataset_key: str
    version: int
    dimension: str
    title: str
    description: str | None
    status: str
    metadata_json: dict[str, Any]
    created_by_membership_id: uuid.UUID | None
    created_at: datetime
    updated_at: datetime


class EvaluationDatasetDetailResponse(BaseModel):
    dataset: EvaluationDatasetResponse
    cases: list[EvaluationCaseResponse]


class EvaluationRunStartRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dataset_id: uuid.UUID
    provider_name: str = Field(default="deterministic_fallback", min_length=1, max_length=64)
    model_name: str = Field(default="deterministic", min_length=1, max_length=128)
    model_version: str = Field(default="v1", min_length=1, max_length=128)
    prompt_version: str = Field(default="p6-eval-v1", min_length=1, max_length=64)
    tool_version: str | None = Field(default=None, max_length=64)
    methodology: str = Field(default="deterministic", min_length=1, max_length=64)
    baseline_run_id: uuid.UUID | None = None
    regression_tolerance: float | None = Field(default=None, ge=0.0, le=1.0)
    min_pass_rate: float | None = Field(default=None, ge=0.0, le=1.0)
    max_hallucination_rate: float | None = Field(default=None, ge=0.0, le=1.0)


class EvaluationCaseResultResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    firm_id: uuid.UUID
    evaluation_run_id: uuid.UUID
    case_id: uuid.UUID
    case_key: str
    dimension: str
    passed: bool
    score: Decimal
    metrics: dict[str, Any]
    deterministic_checks: dict[str, Any]
    model_grade: dict[str, Any] | None
    actual_summary: dict[str, Any]
    failure_reason: str | None
    tokens_used: int
    estimated_cost_usd: Decimal
    latency_ms: int
    created_at: datetime


class EvaluationRunResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    firm_id: uuid.UUID
    dataset_id: uuid.UUID
    dataset_version: int
    dimension: str
    baseline_run_id: uuid.UUID | None
    provider_name: str
    model_name: str
    model_version: str
    prompt_version: str
    tool_version: str | None
    evaluator_version: str
    methodology: str
    reproducible_config: dict[str, Any]
    status: str
    total_cases: int
    passed_cases: int
    failed_cases: int
    summary_metrics: dict[str, Any]
    regression_detected: bool
    regression_summary: dict[str, Any]
    total_tokens: int
    estimated_cost_usd: Decimal
    total_latency_ms: int
    initiated_by_membership_id: uuid.UUID | None
    started_at: datetime
    completed_at: datetime | None
    created_at: datetime


class EvaluationRunDetailResponse(BaseModel):
    run: EvaluationRunResponse
    results: list[EvaluationCaseResultResponse]


class EvaluationRunCompareResponse(BaseModel):
    current_run_id: uuid.UUID
    baseline_run_id: uuid.UUID
    dimension: str
    current_model: str
    baseline_model: str
    regression_detected: bool
    evaluator_version: str
    evaluated_at: str
    tolerance: float
    min_pass_rate: float
    max_hallucination_rate: float
    metric_deltas: dict[str, dict[str, float]]
    breached_gates: list[str]


class AiExecutionTraceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    firm_id: uuid.UUID
    actor_membership_id: uuid.UUID | None
    correlation_id: str | None
    request_id: str | None
    workflow_run_id: uuid.UUID | None
    workflow_step_id: uuid.UUID | None
    tool_execution_id: uuid.UUID | None
    rag_retrieval_log_id: uuid.UUID | None
    operation_type: str
    provider_name: str
    model_name: str
    model_version: str
    prompt_version: str
    tool_version: str | None
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    estimated_cost_usd: Decimal
    latency_ms: int
    retry_count: int
    status: str
    error_category: str | None
    error_code: str | None
    rag_metadata: dict[str, Any]
    sanitized_metadata: dict[str, Any]
    created_at: datetime


class ObservabilityMetricsResponse(BaseModel):
    total_traces: int
    failed_traces: int
    failure_rate: float
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    estimated_cost_usd: Decimal
    avg_latency_ms: float
    total_retries: int
    by_operation: list[dict[str, Any]]
    by_model: list[dict[str, Any]]
    in_process_counters: dict[str, Any] = Field(default_factory=dict)
