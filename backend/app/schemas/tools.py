"""Pydantic v2 API request and response schemas for Phase 2 Secure Tool Calling."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class ToolDefinitionResponse(BaseModel):
    name: str
    version: str
    category: str
    description: str
    access_mode: str
    requires_human_approval: bool
    required_permissions: list[str]
    approval_permissions: list[str]
    timeout_seconds: float
    max_retries: int
    idempotent: bool
    actor_authorized: bool
    input_json_schema: dict[str, Any]
    output_json_schema: dict[str, Any]


class ToolInvokeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tool_version: str | None = Field(default=None, max_length=32)
    arguments: dict[str, Any] = Field(default_factory=dict)
    approval_request_id: uuid.UUID | None = None
    rationale: str | None = Field(default=None, max_length=4000)


class ToolInvokeResponse(BaseModel):
    execution_id: uuid.UUID
    tool_name: str
    tool_version: str
    access_mode: str
    status: str
    output: dict[str, Any]
    approval_request_id: uuid.UUID | None
    idempotent_replay: bool
    latency_ms: int
    attempt_count: int


class ToolProposeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    objective: str = Field(min_length=3, max_length=2000)
    context_text: str = Field(default="", max_length=12_000)
    client_id: uuid.UUID | None = None


class ValidatedToolProposalResponse(BaseModel):
    tool_name: str
    tool_version: str
    access_mode: str
    requires_human_approval: bool
    validated_arguments: dict[str, Any]
    rationale: str


class ToolProposeResponse(BaseModel):
    provider_name: str
    model_name: str
    proposals: list[ValidatedToolProposalResponse]
    injection_signals: list[str]
    latency_ms: int


class ToolExecutionRecordResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    firm_id: uuid.UUID
    client_id: uuid.UUID | None
    actor_membership_id: uuid.UUID | None
    actor_user_id: uuid.UUID | None
    tool_name: str
    tool_version: str
    access_mode: str
    idempotency_key: str | None
    request_hash: str
    approval_request_id: uuid.UUID | None
    proposal_source: str
    input_summary: dict[str, Any]
    output_summary: dict[str, Any]
    status: str
    error_code: str | None
    error_detail: str | None
    latency_ms: int
    attempt_count: int
    created_at: datetime


class ToolApprovalRequestResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    firm_id: uuid.UUID
    client_id: uuid.UUID | None
    requested_by_membership_id: uuid.UUID
    tool_name: str
    tool_version: str
    action_payload: dict[str, Any]
    request_hash: str
    rationale: str
    evidence_refs: list[dict[str, Any]]
    status: str
    decided_by_membership_id: uuid.UUID | None
    decision_notes: str | None
    decided_at: datetime | None
    executed_at: datetime | None
    executed_tool_execution_id: uuid.UUID | None
    version: int
    created_at: datetime
    updated_at: datetime


class ToolApprovalDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Literal["approved", "rejected"]
    decision_notes: str | None = Field(default=None, max_length=2000)
    execute_immediately: bool = False


class ToolApprovalDecisionResponse(BaseModel):
    approval: ToolApprovalRequestResponse
    execution: ToolInvokeResponse | None = None
