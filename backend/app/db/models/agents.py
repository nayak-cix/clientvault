"""Phase 3 Agentic Workflows & Orchestration ORM models: persistent runs and immutable step provenance."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from ..base import Base, CreatedAtMixin, TimestampMixin, UUIDPrimaryKeyMixin


class AgentWorkflowRun(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Persistent, checkpointed, tenant-isolated state-machine workflow instance."""

    __tablename__ = "agent_workflow_runs"
    __table_args__ = (
        UniqueConstraint("firm_id", "id", name="firm_id_id"),
        UniqueConstraint(
            "firm_id",
            "workflow_type",
            "idempotency_key",
            name="firm_type_idem",
        ),
        ForeignKeyConstraint(
            ["firm_id"], ["firms.id"], ondelete="RESTRICT", name="fk_agwf_firm"
        ),
        ForeignKeyConstraint(
            ["firm_id", "client_id"],
            ["clients.firm_id", "clients.id"],
            ondelete="RESTRICT",
            name="fk_agwf_client",
        ),
        ForeignKeyConstraint(
            ["firm_id", "period_id"],
            ["accounting_periods.firm_id", "accounting_periods.id"],
            ondelete="RESTRICT",
            name="fk_agwf_period",
        ),
        ForeignKeyConstraint(
            ["firm_id", "exception_id"],
            ["exceptions.firm_id", "exceptions.id"],
            ondelete="RESTRICT",
            name="fk_agwf_exception",
        ),
        ForeignKeyConstraint(
            ["firm_id", "document_id"],
            ["documents.firm_id", "documents.id"],
            ondelete="RESTRICT",
            name="fk_agwf_document",
        ),
        ForeignKeyConstraint(
            ["firm_id", "reconciliation_run_id"],
            ["reconciliation_runs.firm_id", "reconciliation_runs.id"],
            ondelete="RESTRICT",
            name="fk_agwf_recon_run",
        ),
        ForeignKeyConstraint(
            ["firm_id", "initiated_by_membership_id"],
            ["firm_memberships.firm_id", "firm_memberships.id"],
            ondelete="RESTRICT",
            name="fk_agwf_initiator",
        ),
        ForeignKeyConstraint(
            ["background_job_id"],
            ["background_jobs.id"],
            ondelete="SET NULL",
            name="fk_agwf_job",
        ),
        ForeignKeyConstraint(
            ["firm_id", "pending_approval_request_id"],
            ["tool_approval_requests.firm_id", "tool_approval_requests.id"],
            ondelete="SET NULL",
            name="fk_agwf_pending_approval",
        ),
        CheckConstraint(
            "workflow_type IN ('financial_investigation', 'reconciliation_investigation', 'document_intelligence', 'close_coordination')",
            name="workflow_type_valid",
        ),
        CheckConstraint(
            "current_state IN ('queued', 'gathering_evidence', 'retrieving_knowledge', 'analyzing', 'recommending', 'awaiting_approval', 'executing_approved_action', 'paused', 'completed', 'failed', 'cancelled')",
            name="current_state_valid",
        ),
        CheckConstraint(
            "request_hash ~ '^[0-9a-f]{64}$'", name="request_hash_sha256"
        ),
        CheckConstraint("attempt_count >= 0", name="attempt_non_negative"),
        CheckConstraint("max_attempts >= 1", name="max_attempts_positive"),
        CheckConstraint("step_timeout_seconds >= 1", name="timeout_positive"),
        CheckConstraint("version >= 1", name="version_positive"),
        Index(
            "ix_agwf_firm_state",
            "firm_id",
            "current_state",
            "created_at",
        ),
        Index(
            "ix_agwf_firm_client",
            "firm_id",
            "client_id",
            "workflow_type",
        ),
    )

    firm_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    client_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    period_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    exception_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    document_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    reconciliation_run_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    workflow_type: Mapped[str] = mapped_column(String(48), nullable=False)
    current_state: Mapped[str] = mapped_column(
        String(40), nullable=False, default="queued", server_default=text("'queued'")
    )
    idempotency_key: Mapped[str] = mapped_column(String(160), nullable=False)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    initiated_by_membership_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False
    )
    background_job_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    pending_approval_request_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    input_parameters: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    checkpoint_data: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    evidence_bundle: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    final_report: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    requires_human_approval: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("FALSE")
    )
    attempt_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    max_attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, default=3, server_default=text("3")
    )
    step_timeout_seconds: Mapped[int] = mapped_column(
        Integer, nullable=False, default=30, server_default=text("30")
    )
    failure_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    failure_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )
    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    paused_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class AgentWorkflowStep(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Append-only immutable step transition, agent reasoning, citation, and tool execution trace."""

    __tablename__ = "agent_workflow_steps"
    __table_args__ = (
        UniqueConstraint(
            "firm_id", "workflow_run_id", "step_order", name="firm_run_order"
        ),
        ForeignKeyConstraint(
            ["firm_id"], ["firms.id"], ondelete="RESTRICT", name="fk_agstep_firm"
        ),
        ForeignKeyConstraint(
            ["firm_id", "workflow_run_id"],
            ["agent_workflow_runs.firm_id", "agent_workflow_runs.id"],
            ondelete="CASCADE",
            name="fk_agstep_run",
        ),
        CheckConstraint("step_order >= 1", name="step_order_positive"),
        CheckConstraint(
            "status IN ('succeeded', 'waiting_approval', 'paused', 'failed', 'skipped')",
            name="status_valid",
        ),
        CheckConstraint("latency_ms >= 0", name="latency_non_negative"),
        CheckConstraint("attempt_number >= 1", name="attempt_positive"),
        Index(
            "ix_agstep_firm_run",
            "firm_id",
            "workflow_run_id",
            "step_order",
        ),
    )

    firm_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    workflow_run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False
    )
    step_order: Mapped[int] = mapped_column(Integer, nullable=False)
    agent_name: Mapped[str] = mapped_column(String(64), nullable=False)
    from_state: Mapped[str] = mapped_column(String(40), nullable=False)
    to_state: Mapped[str] = mapped_column(String(40), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    tool_execution_ids: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    model_provider: Mapped[str | None] = mapped_column(String(64), nullable=True)
    model_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    prompt_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    input_summary: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    output_summary: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    citations: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    token_usage: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    latency_ms: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    attempt_number: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_detail: Mapped[str | None] = mapped_column(Text, nullable=True)
