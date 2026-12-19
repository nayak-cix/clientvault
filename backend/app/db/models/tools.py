"""Phase 2 Secure Tool Calling ORM models: immutable execution logs and human approval gates."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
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


class ToolApprovalRequest(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Human-in-the-loop approval gate for state-changing or high-risk tool invocations."""

    __tablename__ = "tool_approval_requests"
    __table_args__ = (
        UniqueConstraint("firm_id", "id", name="firm_id_id"),
        ForeignKeyConstraint(
            ["firm_id"], ["firms.id"], ondelete="RESTRICT", name="fk_toolappr_firm"
        ),
        ForeignKeyConstraint(
            ["firm_id", "client_id"],
            ["clients.firm_id", "clients.id"],
            ondelete="RESTRICT",
            name="fk_toolappr_client",
        ),
        ForeignKeyConstraint(
            ["firm_id", "requested_by_membership_id"],
            ["firm_memberships.firm_id", "firm_memberships.id"],
            ondelete="RESTRICT",
            name="fk_toolappr_requester",
        ),
        ForeignKeyConstraint(
            ["firm_id", "decided_by_membership_id"],
            ["firm_memberships.firm_id", "firm_memberships.id"],
            ondelete="SET NULL",
            name="fk_toolappr_decider",
        ),
        CheckConstraint(
            "status IN ('pending', 'approved', 'rejected', 'executed', 'expired')",
            name="status_valid",
        ),
        CheckConstraint(
            "request_hash ~ '^[0-9a-f]{64}$'", name="request_hash_sha256"
        ),
        CheckConstraint(
            "decided_by_membership_id IS NULL OR decided_by_membership_id <> requested_by_membership_id",
            name="separation_of_duties",
        ),
        CheckConstraint("version >= 1", name="version_positive"),
        Index(
            "ix_toolappr_firm_status",
            "firm_id",
            "status",
            "created_at",
        ),
    )

    firm_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    client_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    requested_by_membership_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False
    )
    tool_name: Mapped[str] = mapped_column(String(80), nullable=False)
    tool_version: Mapped[str] = mapped_column(String(32), nullable=False)
    action_payload: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    rationale: Mapped[str] = mapped_column(Text, nullable=False)
    evidence_refs: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="pending", server_default=text("'pending'")
    )
    decided_by_membership_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    decision_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    executed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    executed_tool_execution_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )


class ToolExecution(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Append-only immutable audit log of every tool validation, rejection, approval gate, and execution."""

    __tablename__ = "tool_executions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["firm_id"], ["firms.id"], ondelete="RESTRICT", name="fk_toolexec_firm"
        ),
        ForeignKeyConstraint(
            ["firm_id", "actor_membership_id"],
            ["firm_memberships.firm_id", "firm_memberships.id"],
            ondelete="SET NULL",
            name="fk_toolexec_actor_member",
        ),
        ForeignKeyConstraint(
            ["actor_user_id"],
            ["users.id"],
            ondelete="RESTRICT",
            name="fk_toolexec_actor_user",
        ),
        ForeignKeyConstraint(
            ["firm_id", "approval_request_id"],
            ["tool_approval_requests.firm_id", "tool_approval_requests.id"],
            ondelete="RESTRICT",
            name="fk_toolexec_approval",
        ),
        CheckConstraint(
            "access_mode IN ('read_only', 'state_changing')",
            name="access_mode_valid",
        ),
        CheckConstraint(
            "proposal_source IN ('api', 'llm_proposal', 'agent_workflow', 'approval_execution')",
            name="proposal_source_valid",
        ),
        CheckConstraint(
            "status IN ('succeeded', 'rejected_auth', 'rejected_validation', 'failed', 'timed_out', 'pending_approval')",
            name="status_valid",
        ),
        CheckConstraint(
            "request_hash ~ '^[0-9a-f]{64}$'", name="request_hash_sha256"
        ),
        CheckConstraint("latency_ms >= 0", name="latency_non_negative"),
        CheckConstraint("attempt_count >= 1", name="attempt_positive"),
        Index(
            "uq_tool_executions_firm_idem",
            "firm_id",
            "tool_name",
            "idempotency_key",
            unique=True,
            postgresql_where=text(
                "idempotency_key IS NOT NULL AND status IN ('succeeded', 'pending_approval')"
            ),
        ),
        Index(
            "ix_toolexec_firm_tool_created",
            "firm_id",
            "tool_name",
            "created_at",
        ),
    )

    firm_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    client_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    actor_membership_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    tool_name: Mapped[str] = mapped_column(String(80), nullable=False)
    tool_version: Mapped[str] = mapped_column(String(32), nullable=False)
    access_mode: Mapped[str] = mapped_column(String(24), nullable=False)
    idempotency_key: Mapped[str | None] = mapped_column(String(160), nullable=True)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    approval_request_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    proposal_source: Mapped[str] = mapped_column(
        String(32), nullable=False, default="api", server_default=text("'api'")
    )
    input_summary: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    output_summary: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    latency_ms: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    attempt_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )
