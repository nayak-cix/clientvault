"""Phase 4 LLM Evaluation & Observability ORM models."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from ..base import Base, CreatedAtMixin, TimestampMixin, UUIDPrimaryKeyMixin


class AiExecutionTrace(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Append-only structured observability trace across RAG, tools, extraction, and agents."""

    __tablename__ = "ai_execution_traces"
    __table_args__ = (
        UniqueConstraint("firm_id", "id", name="uq_aitrace_firm_id"),
        ForeignKeyConstraint(
            ["firm_id"], ["firms.id"], ondelete="RESTRICT", name="fk_aitrace_firm"
        ),
        ForeignKeyConstraint(
            ["firm_id", "workflow_run_id"],
            ["agent_workflow_runs.firm_id", "agent_workflow_runs.id"],
            ondelete="RESTRICT",
            name="fk_aitrace_workflow_run",
        ),
        ForeignKeyConstraint(
            ["firm_id", "actor_membership_id"],
            ["firm_memberships.firm_id", "firm_memberships.id"],
            ondelete="RESTRICT",
            name="fk_aitrace_actor_member",
        ),
        CheckConstraint(
            "operation_type IN ('extraction', 'rag_retrieval', 'tool_execution', 'agent_step', 'agent_workflow', 'analysis', 'evaluation')",
            name="operation_type_valid",
        ),
        CheckConstraint(
            "status IN ('succeeded', 'failed', 'rejected', 'timed_out', 'pending_approval', 'fallback')",
            name="status_valid",
        ),
        CheckConstraint("prompt_tokens >= 0", name="prompt_tokens_non_negative"),
        CheckConstraint("completion_tokens >= 0", name="completion_tokens_non_negative"),
        CheckConstraint("total_tokens >= 0", name="total_tokens_non_negative"),
        CheckConstraint("estimated_cost_usd >= 0", name="cost_non_negative"),
        CheckConstraint("latency_ms >= 0", name="latency_non_negative"),
        CheckConstraint("retry_count >= 0", name="retry_count_non_negative"),
        Index("ix_aitraces_firm_created", "firm_id", "created_at"),
        Index("ix_aitraces_firm_correlation", "firm_id", "correlation_id"),
        Index("ix_aitraces_firm_workflow", "firm_id", "workflow_run_id", "created_at"),
        Index("ix_aitraces_firm_op_status", "firm_id", "operation_type", "status", "created_at"),
    )

    firm_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    actor_membership_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    correlation_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    request_id: Mapped[str | None] = mapped_column(String(128), nullable=True)

    workflow_run_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    workflow_step_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    tool_execution_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    rag_retrieval_log_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )

    operation_type: Mapped[str] = mapped_column(String(32), nullable=False)
    provider_name: Mapped[str] = mapped_column(String(64), nullable=False)
    model_name: Mapped[str] = mapped_column(String(128), nullable=False)
    model_version: Mapped[str] = mapped_column(String(128), nullable=False, default="v1")
    prompt_version: Mapped[str] = mapped_column(String(64), nullable=False, default="unversioned")
    tool_version: Mapped[str | None] = mapped_column(String(64), nullable=True)

    prompt_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    completion_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    estimated_cost_usd: Mapped[Decimal] = mapped_column(
        Numeric(12, 6), nullable=False, default=Decimal("0.000000")
    )
    latency_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    retry_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    status: Mapped[str] = mapped_column(String(32), nullable=False)
    error_category: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)

    rag_metadata: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    sanitized_metadata: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )


class EvaluationDataset(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Versioned evaluation dataset scoped cleanly to a tenant firm."""

    __tablename__ = "ai_evaluation_datasets"
    __table_args__ = (
        UniqueConstraint("firm_id", "id", name="uq_evds_firm_id"),
        UniqueConstraint(
            "firm_id", "dataset_key", "version", name="uq_evds_firm_key_version"
        ),
        ForeignKeyConstraint(
            ["firm_id"], ["firms.id"], ondelete="RESTRICT", name="fk_evds_firm"
        ),
        ForeignKeyConstraint(
            ["firm_id", "created_by_membership_id"],
            ["firm_memberships.firm_id", "firm_memberships.id"],
            ondelete="RESTRICT",
            name="fk_evds_creator",
        ),
        CheckConstraint(
            "dimension IN ('extraction', 'rag', 'tool_calling', 'agent')",
            name="dimension_valid",
        ),
        CheckConstraint("status IN ('active', 'archived')", name="status_valid"),
        CheckConstraint("version >= 1", name="version_positive"),
        Index("ix_evds_firm_dimension", "firm_id", "dimension", "status"),
    )

    firm_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    dataset_key: Mapped[str] = mapped_column(String(128), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    dimension: Mapped[str] = mapped_column(String(32), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    created_by_membership_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )


class EvaluationCase(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Ground-truth evaluation test case attached to a versioned EvaluationDataset."""

    __tablename__ = "ai_evaluation_cases"
    __table_args__ = (
        UniqueConstraint("firm_id", "id", name="uq_evcase_firm_id"),
        UniqueConstraint(
            "firm_id", "dataset_id", "case_key", name="uq_evcase_firm_ds_key"
        ),
        ForeignKeyConstraint(
            ["firm_id"], ["firms.id"], ondelete="RESTRICT", name="fk_evcase_firm"
        ),
        ForeignKeyConstraint(
            ["firm_id", "dataset_id"],
            ["ai_evaluation_datasets.firm_id", "ai_evaluation_datasets.id"],
            ondelete="CASCADE",
            name="fk_evcase_dataset",
        ),
        CheckConstraint(
            "dimension IN ('extraction', 'rag', 'tool_calling', 'agent')",
            name="dimension_valid",
        ),
        CheckConstraint(
            "grading_mode IN ('deterministic', 'hybrid')",
            name="grading_mode_valid",
        ),
        Index("ix_evcases_firm_dataset", "firm_id", "dataset_id", "created_at"),
    )

    firm_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    dataset_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    case_key: Mapped[str] = mapped_column(String(128), nullable=False)
    dimension: Mapped[str] = mapped_column(String(32), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    input_payload: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    expected_output: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    grading_mode: Mapped[str] = mapped_column(
        String(24), nullable=False, default="deterministic"
    )
    tags: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )


class EvaluationRun(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Reproducible evaluation execution with model/prompt versioning and regression gate outcome."""

    __tablename__ = "ai_evaluation_runs"
    __table_args__ = (
        UniqueConstraint("firm_id", "id", name="uq_evrun_firm_id"),
        ForeignKeyConstraint(
            ["firm_id"], ["firms.id"], ondelete="RESTRICT", name="fk_evrun_firm"
        ),
        ForeignKeyConstraint(
            ["firm_id", "dataset_id"],
            ["ai_evaluation_datasets.firm_id", "ai_evaluation_datasets.id"],
            ondelete="RESTRICT",
            name="fk_evrun_dataset",
        ),
        ForeignKeyConstraint(
            ["firm_id", "baseline_run_id"],
            ["ai_evaluation_runs.firm_id", "ai_evaluation_runs.id"],
            ondelete="RESTRICT",
            name="fk_evrun_baseline",
        ),
        ForeignKeyConstraint(
            ["firm_id", "initiated_by_membership_id"],
            ["firm_memberships.firm_id", "firm_memberships.id"],
            ondelete="RESTRICT",
            name="fk_evrun_initiator",
        ),
        CheckConstraint(
            "dimension IN ('extraction', 'rag', 'tool_calling', 'agent')",
            name="dimension_valid",
        ),
        CheckConstraint(
            "status IN ('running', 'completed', 'failed')",
            name="status_valid",
        ),
        CheckConstraint("total_cases >= 0", name="total_cases_non_negative"),
        CheckConstraint("passed_cases >= 0", name="passed_cases_non_negative"),
        CheckConstraint("failed_cases >= 0", name="failed_cases_non_negative"),
        CheckConstraint("total_tokens >= 0", name="total_tokens_non_negative"),
        CheckConstraint("estimated_cost_usd >= 0", name="cost_non_negative"),
        CheckConstraint("total_latency_ms >= 0", name="latency_non_negative"),
        Index("ix_evruns_firm_dim_created", "firm_id", "dimension", "created_at"),
        Index("ix_evruns_firm_dataset", "firm_id", "dataset_id", "created_at"),
    )

    firm_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    dataset_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    dataset_version: Mapped[int] = mapped_column(Integer, nullable=False)
    dimension: Mapped[str] = mapped_column(String(32), nullable=False)
    baseline_run_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)

    provider_name: Mapped[str] = mapped_column(String(64), nullable=False)
    model_name: Mapped[str] = mapped_column(String(128), nullable=False)
    model_version: Mapped[str] = mapped_column(String(128), nullable=False, default="v1")
    prompt_version: Mapped[str] = mapped_column(String(64), nullable=False)
    tool_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    evaluator_version: Mapped[str] = mapped_column(String(64), nullable=False)
    methodology: Mapped[str] = mapped_column(String(64), nullable=False, default="deterministic")

    reproducible_config: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="running")

    total_cases: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    passed_cases: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    failed_cases: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    summary_metrics: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )

    regression_detected: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    regression_summary: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )

    total_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    estimated_cost_usd: Mapped[Decimal] = mapped_column(
        Numeric(12, 6), nullable=False, default=Decimal("0.000000")
    )
    total_latency_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    initiated_by_membership_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class EvaluationCaseResult(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Append-only immutable provenance record for a single evaluated test case."""

    __tablename__ = "ai_evaluation_case_results"
    __table_args__ = (
        UniqueConstraint("firm_id", "id", name="uq_evres_firm_id"),
        UniqueConstraint(
            "firm_id", "evaluation_run_id", "case_id", name="uq_evres_firm_run_case"
        ),
        ForeignKeyConstraint(
            ["firm_id"], ["firms.id"], ondelete="RESTRICT", name="fk_evres_firm"
        ),
        ForeignKeyConstraint(
            ["firm_id", "evaluation_run_id"],
            ["ai_evaluation_runs.firm_id", "ai_evaluation_runs.id"],
            ondelete="RESTRICT",
            name="fk_evres_run",
        ),
        ForeignKeyConstraint(
            ["firm_id", "case_id"],
            ["ai_evaluation_cases.firm_id", "ai_evaluation_cases.id"],
            ondelete="RESTRICT",
            name="fk_evres_case",
        ),
        CheckConstraint(
            "dimension IN ('extraction', 'rag', 'tool_calling', 'agent')",
            name="dimension_valid",
        ),
        CheckConstraint("score >= 0 AND score <= 1", name="score_unit_interval"),
        CheckConstraint("tokens_used >= 0", name="tokens_non_negative"),
        CheckConstraint("estimated_cost_usd >= 0", name="cost_non_negative"),
        CheckConstraint("latency_ms >= 0", name="latency_non_negative"),
        Index("ix_evres_firm_run", "firm_id", "evaluation_run_id", "created_at"),
    )

    firm_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    evaluation_run_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    case_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    case_key: Mapped[str] = mapped_column(String(128), nullable=False)
    dimension: Mapped[str] = mapped_column(String(32), nullable=False)

    passed: Mapped[bool] = mapped_column(Boolean, nullable=False)
    score: Mapped[Decimal] = mapped_column(
        Numeric(6, 4), nullable=False, default=Decimal("0.0000")
    )
    metrics: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    deterministic_checks: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    model_grade: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    actual_summary: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    failure_reason: Mapped[str | None] = mapped_column(String(500), nullable=True)

    tokens_used: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    estimated_cost_usd: Mapped[Decimal] = mapped_column(
        Numeric(12, 6), nullable=False, default=Decimal("0.000000")
    )
    latency_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
