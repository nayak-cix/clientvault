"""Pydantic v2 API request and response schemas for Phase 3 Agentic Workflows & Orchestration."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.ai.agents.state_machine import WorkflowState, WorkflowType


class WorkflowCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    workflow_type: WorkflowType
    client_id: uuid.UUID
    period_id: uuid.UUID | None = None
    exception_id: uuid.UUID | None = None
    document_id: uuid.UUID | None = None
    reconciliation_run_id: uuid.UUID | None = None
    input_parameters: dict[str, Any] = Field(default_factory=dict)
    execute_synchronously: bool = True
    max_attempts: int = Field(default=3, ge=1, le=10)
    step_timeout_seconds: int = Field(default=30, ge=1, le=300)


class WorkflowTransitionActionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int | None = Field(default=None, ge=1)
    reason: str | None = Field(default=None, max_length=500)


class AgentWorkflowStepResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    firm_id: uuid.UUID
    workflow_run_id: uuid.UUID
    step_order: int
    agent_name: str
    from_state: str
    to_state: str
    status: str
    tool_execution_ids: list[str]
    model_provider: str | None
    model_name: str | None
    prompt_version: str | None
    input_summary: dict[str, Any]
    output_summary: dict[str, Any]
    citations: list[dict[str, Any]]
    token_usage: dict[str, Any]
    latency_ms: int
    attempt_number: int
    error_code: str | None
    error_detail: str | None
    created_at: datetime


class AgentWorkflowRunResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    firm_id: uuid.UUID
    client_id: uuid.UUID
    period_id: uuid.UUID | None
    exception_id: uuid.UUID | None
    document_id: uuid.UUID | None
    reconciliation_run_id: uuid.UUID | None
    workflow_type: WorkflowType
    current_state: WorkflowState
    idempotency_key: str
    request_hash: str
    initiated_by_membership_id: uuid.UUID
    pending_approval_request_id: uuid.UUID | None
    checkpoint_data: dict[str, Any]
    evidence_bundle: dict[str, Any]
    final_report: dict[str, Any] | None
    requires_human_approval: bool
    attempt_count: int
    max_attempts: int
    step_timeout_seconds: int
    failure_code: str | None
    failure_reason: str | None
    version: int
    started_at: datetime | None
    paused_at: datetime | None
    completed_at: datetime | None
    created_at: datetime
    updated_at: datetime


class AgentWorkflowDetailResponse(BaseModel):
    workflow: AgentWorkflowRunResponse
    steps: list[AgentWorkflowStepResponse]


class WorkflowApprovalDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Literal["approved", "rejected"]
    decision_notes: str | None = Field(default=None, max_length=2000)
    resume_immediately: bool = True
