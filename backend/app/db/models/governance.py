"""Domains 15-18: Audit Events, Background Jobs, System Configuration, Retention & Deletion."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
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

from ..base import Base, CreatedAtMixin, TimestampMixin, UUIDPrimaryKeyMixin, utc_now


class AuditEvent(UUIDPrimaryKeyMixin, Base):
    """Append-only, hash-chained audit trail record protected by DB immutability rules."""

    __tablename__ = "audit_events"
    __table_args__ = (
        ForeignKeyConstraint(
            ["firm_id", "actor_membership_id"],
            ["firm_memberships.firm_id", "firm_memberships.id"],
            ondelete="RESTRICT",
            name="fk_audit_membership",
        ),
        CheckConstraint(
            "event_hash ~ '^[0-9a-f]{64}$'",
            name="event_hash_sha256",
        ),
        CheckConstraint(
            "prev_event_hash IS NULL OR prev_event_hash ~ '^[0-9a-f]{64}$'",
            name="prev_hash_sha256",
        ),
        Index("ix_audit_firm_occurred", "firm_id", "occurred_at"),
        Index("ix_audit_firm_entity", "firm_id", "entity_type", "entity_id"),
        Index(
            "uq_audit_events_firm_prev_hash",
            "firm_id",
            "prev_event_hash",
            unique=True,
            postgresql_where=text("prev_event_hash IS NOT NULL"),
        ),
        Index(
            "uq_audit_events_firm_genesis",
            "firm_id",
            unique=True,
            postgresql_where=text("prev_event_hash IS NULL"),
        ),
    )

    firm_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("firms.id", ondelete="RESTRICT"),
        nullable=False,
    )
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    actor_membership_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    actor_role: Mapped[str] = mapped_column(String(64), nullable=False)
    action: Mapped[str] = mapped_column(String(80), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(64), nullable=False)
    entity_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    previous_state_ref: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    new_state_ref: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    evidence_refs: Mapped[list] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    correlation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    request_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    prev_event_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    event_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        server_default=text("timezone('UTC', now())"),
    )


class BackgroundJob(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Idempotent background processing metadata (reconciliation, document scan, export)."""

    __tablename__ = "background_jobs"
    __table_args__ = (
        UniqueConstraint("firm_id", "idempotency_key", name="firm_idempotency_key"),
        CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'failed', 'dead_letter')",
            name="status_valid",
        ),
        CheckConstraint("attempt_count >= 0", name="attempt_non_negative"),
        CheckConstraint("max_attempts >= 1", name="max_attempts_positive"),
        Index("ix_jobs_firm_status", "firm_id", "status", "created_at"),
    )

    firm_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("firms.id", ondelete="RESTRICT"),
        nullable=False,
    )
    job_type: Mapped[str] = mapped_column(String(64), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(160), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="queued")
    payload_metadata: Mapped[dict] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    locked_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    locked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    error_summary: Mapped[str | None] = mapped_column(Text, nullable=True)


class SystemConfiguration(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Non-secret global and tenant-level operational configuration settings."""

    __tablename__ = "system_configurations"
    __table_args__ = (
        CheckConstraint("is_secret = FALSE", name="no_secrets_in_config_table"),
        Index(
            "uq_sysconfig_global_key",
            "config_key",
            unique=True,
            postgresql_where=text("firm_id IS NULL"),
        ),
        Index(
            "uq_sysconfig_firm_key",
            "firm_id",
            "config_key",
            unique=True,
            postgresql_where=text("firm_id IS NOT NULL"),
        ),
    )

    firm_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("firms.id", ondelete="RESTRICT"),
        nullable=True,
    )
    config_key: Mapped[str] = mapped_column(String(128), nullable=False)
    config_value: Mapped[dict] = mapped_column(JSONB, nullable=False)
    is_secret: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    updated_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )


class RetentionPolicy(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """DPDP/GDPR and statutory financial record retention rules per tenant."""

    __tablename__ = "retention_policies"
    __table_args__ = (
        UniqueConstraint("firm_id", "id", name="firm_id_id"),
        UniqueConstraint("firm_id", "record_category", name="firm_category"),
        CheckConstraint(
            "record_category IN ('financial_ledger', 'reconciliation', 'exception_investigation', 'document_evidence', 'audit_log', 'pii_account')",
            name="record_category_valid",
        ),
        CheckConstraint(
            "retention_days >= 365 OR record_category = 'pii_account'",
            name="statutory_minimum_days",
        ),
        CheckConstraint(
            "legal_framework IN ('DPDP', 'GDPR', 'STATUTORY_TAX', 'FIRM_POLICY')",
            name="legal_framework_valid",
        ),
    )

    firm_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("firms.id", ondelete="RESTRICT"),
        nullable=False,
    )
    record_category: Mapped[str] = mapped_column(String(64), nullable=False)
    retention_days: Mapped[int] = mapped_column(Integer, nullable=False)
    legal_framework: Mapped[str] = mapped_column(String(64), nullable=False)
    auto_archive: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class DeletionRecord(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Audited DPDP/GDPR deletion and legal-hold evaluation workflow."""

    __tablename__ = "deletion_records"
    __table_args__ = (
        ForeignKeyConstraint(
            ["firm_id", "retention_policy_id"],
            ["retention_policies.firm_id", "retention_policies.id"],
            ondelete="RESTRICT",
            name="fk_del_retention_policy",
        ),
        ForeignKeyConstraint(
            ["firm_id", "requested_by_membership_id"],
            ["firm_memberships.firm_id", "firm_memberships.id"],
            ondelete="RESTRICT",
            name="fk_del_requester",
        ),
        ForeignKeyConstraint(
            ["firm_id", "approved_by_membership_id"],
            ["firm_memberships.firm_id", "firm_memberships.id"],
            ondelete="RESTRICT",
            name="fk_del_approver",
        ),
        CheckConstraint(
            "status IN ('requested', 'approved', 'blocked_legal_hold', 'executed', 'rejected')",
            name="status_valid",
        ),
        CheckConstraint(
            "approved_by_membership_id IS NULL OR approved_by_membership_id <> requested_by_membership_id",
            name="separation_of_duties",
        ),
        Index("ix_deletion_firm_status", "firm_id", "status"),
    )

    firm_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    retention_policy_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False
    )
    subject_type: Mapped[str] = mapped_column(String(64), nullable=False)
    subject_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    legal_basis: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="requested")
    requested_by_membership_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False
    )
    approved_by_membership_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    scheduled_for: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    executed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)


class IdempotencyRecord(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Tenant-scoped API write idempotency registry with payload hash conflict checks."""

    __tablename__ = "idempotency_records"
    __table_args__ = (
        UniqueConstraint(
            "firm_id",
            "operation",
            "idempotency_key",
            name="firm_operation_key",
        ),
        CheckConstraint("request_hash ~ '^[0-9a-f]{64}$'", name="request_hash_sha256"),
        CheckConstraint("status_code >= 100 AND status_code < 600", name="status_code_valid"),
        Index("ix_idempotency_firm_expires", "firm_id", "expires_at"),
    )

    firm_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("firms.id", ondelete="RESTRICT"),
        nullable=False,
    )
    operation: Mapped[str] = mapped_column(String(80), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(160), nullable=False)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    resource_type: Mapped[str] = mapped_column(String(64), nullable=False)
    resource_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    status_code: Mapped[int] = mapped_column(Integer, nullable=False)
    response_payload: Mapped[dict] = mapped_column(JSONB, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
