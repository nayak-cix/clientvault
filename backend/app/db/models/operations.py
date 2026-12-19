"""Domains 9-14: Reconciliation, Exceptions, Investigation, Evidence, Approvals, Comments, Assignments."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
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
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from ..base import Base, CreatedAtMixin, TimestampMixin, UUIDPrimaryKeyMixin, utc_now


class ReconciliationRun(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Derived reconciliation execution header for a client account and period."""

    __tablename__ = "reconciliation_runs"
    __table_args__ = (
        UniqueConstraint("firm_id", "id", name="firm_id_id"),
        UniqueConstraint("firm_id", "idempotency_key", name="firm_idempotency_key"),
        ForeignKeyConstraint(
            ["firm_id", "client_id"],
            ["clients.firm_id", "clients.id"],
            ondelete="RESTRICT",
            name="fk_recon_run_client",
        ),
        ForeignKeyConstraint(
            ["firm_id", "period_id"],
            ["accounting_periods.firm_id", "accounting_periods.id"],
            ondelete="RESTRICT",
            name="fk_recon_run_period",
        ),
        ForeignKeyConstraint(
            ["firm_id", "financial_account_id"],
            ["financial_accounts.firm_id", "financial_accounts.id"],
            ondelete="RESTRICT",
            name="fk_recon_run_acc",
        ),
        ForeignKeyConstraint(
            ["firm_id", "initiated_by_membership_id"],
            ["firm_memberships.firm_id", "firm_memberships.id"],
            ondelete="SET NULL",
            name="fk_recon_run_actor",
        ),
        CheckConstraint(
            "run_status IN ('queued', 'running', 'completed', 'failed')",
            name="run_status_valid",
        ),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="currency_iso4217"),
        Index(
            "ix_recon_runs_firm_period_acc",
            "firm_id",
            "period_id",
            "financial_account_id",
        ),
    )

    firm_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    client_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    period_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    financial_account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False
    )
    idempotency_key: Mapped[str] = mapped_column(String(160), nullable=False)
    run_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="queued"
    )
    initiated_by_membership_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    total_source_amount: Mapped[Decimal] = mapped_column(
        Numeric(18, 4), nullable=False, default=Decimal("0.0000")
    )
    total_ledger_amount: Mapped[Decimal] = mapped_column(
        Numeric(18, 4), nullable=False, default=Decimal("0.0000")
    )
    net_variance_amount: Mapped[Decimal] = mapped_column(
        Numeric(18, 4), nullable=False, default=Decimal("0.0000")
    )
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)


class ReconciliationMatch(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Derived matching result linking source transactions and ledger entries."""

    __tablename__ = "reconciliation_matches"
    __table_args__ = (
        UniqueConstraint("firm_id", "id", name="firm_id_id"),
        ForeignKeyConstraint(
            ["firm_id", "reconciliation_run_id"],
            ["reconciliation_runs.firm_id", "reconciliation_runs.id"],
            ondelete="RESTRICT",
            name="fk_recon_match_run",
        ),
        ForeignKeyConstraint(
            ["firm_id", "client_id"],
            ["clients.firm_id", "clients.id"],
            ondelete="RESTRICT",
            name="fk_recon_match_client",
        ),
        ForeignKeyConstraint(
            ["firm_id", "period_id"],
            ["accounting_periods.firm_id", "accounting_periods.id"],
            ondelete="RESTRICT",
            name="fk_recon_match_period",
        ),
        ForeignKeyConstraint(
            ["firm_id", "source_transaction_id"],
            ["transactions.firm_id", "transactions.id"],
            ondelete="RESTRICT",
            name="fk_recon_match_tx",
        ),
        ForeignKeyConstraint(
            ["firm_id", "ledger_entry_id"],
            ["ledger_entries.firm_id", "ledger_entries.id"],
            ondelete="RESTRICT",
            name="fk_recon_match_le",
        ),
        CheckConstraint(
            "source_transaction_id IS NOT NULL OR ledger_entry_id IS NOT NULL",
            name="at_least_one_side",
        ),
        CheckConstraint(
            "match_status IN ('matched', 'unmatched', 'partially_matched')",
            name="match_status_valid",
        ),
        CheckConstraint("matched_amount >= 0", name="matched_amount_non_negative"),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="currency_iso4217"),
        Index(
            "ix_recon_matches_firm_run_status",
            "firm_id",
            "reconciliation_run_id",
            "match_status",
        ),
    )

    firm_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    reconciliation_run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False
    )
    client_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    period_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    source_transaction_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    ledger_entry_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    match_status: Mapped[str] = mapped_column(String(32), nullable=False)
    matched_amount: Mapped[Decimal] = mapped_column(
        Numeric(18, 4), nullable=False, default=Decimal("0.0000")
    )
    variance_amount: Mapped[Decimal] = mapped_column(
        Numeric(18, 4), nullable=False, default=Decimal("0.0000")
    )
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    matching_rationale: Mapped[str] = mapped_column(Text, nullable=False)


class ExceptionRecord(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Prioritised accounting discrepancy requiring investigation and sign-off."""

    __tablename__ = "exceptions"
    __table_args__ = (
        UniqueConstraint("firm_id", "id", name="firm_id_id"),
        UniqueConstraint("firm_id", "exception_ref", name="firm_exception_ref"),
        ForeignKeyConstraint(
            ["firm_id", "client_id"],
            ["clients.firm_id", "clients.id"],
            ondelete="RESTRICT",
            name="fk_exc_client",
        ),
        ForeignKeyConstraint(
            ["firm_id", "period_id"],
            ["accounting_periods.firm_id", "accounting_periods.id"],
            ondelete="RESTRICT",
            name="fk_exc_period",
        ),
        ForeignKeyConstraint(
            ["firm_id", "financial_account_id"],
            ["financial_accounts.firm_id", "financial_accounts.id"],
            ondelete="RESTRICT",
            name="fk_exc_fin_acc",
        ),
        ForeignKeyConstraint(
            ["firm_id", "reconciliation_match_id"],
            ["reconciliation_matches.firm_id", "reconciliation_matches.id"],
            ondelete="RESTRICT",
            name="fk_exc_recon_match",
        ),
        ForeignKeyConstraint(
            ["firm_id", "transaction_id"],
            ["transactions.firm_id", "transactions.id"],
            ondelete="RESTRICT",
            name="fk_exc_tx",
        ),
        ForeignKeyConstraint(
            ["firm_id", "assignee_membership_id"],
            ["firm_memberships.firm_id", "firm_memberships.id"],
            ondelete="SET NULL",
            name="fk_exc_assignee",
        ),
        CheckConstraint(
            "classification IN ('system_anomaly', 'confirmed_error', 'false_positive')",
            name="classification_valid",
        ),
        CheckConstraint(
            "severity IN ('low', 'medium', 'high', 'critical')",
            name="severity_valid",
        ),
        CheckConstraint(
            "materiality IN ('standard', 'material')",
            name="materiality_valid",
        ),
        CheckConstraint("impact_amount >= 0", name="impact_non_negative"),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="currency_iso4217"),
        CheckConstraint(
            "status IN ('open', 'evidence_requested', 'reviewed', 'approved', 'escalated', 'resolved', 'dismissed')",
            name="status_valid",
        ),
        Index(
            "ix_exceptions_firm_status_sev",
            "firm_id",
            "status",
            "severity",
            "ageing_started_at",
        ),
        Index("ix_exceptions_firm_client_period", "firm_id", "client_id", "period_id"),
    )

    firm_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    client_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    period_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    financial_account_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    reconciliation_match_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    transaction_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    exception_ref: Mapped[str] = mapped_column(String(40), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    flagged_reason: Mapped[str] = mapped_column(Text, nullable=False)
    required_action: Mapped[str] = mapped_column(Text, nullable=False)
    classification: Mapped[str] = mapped_column(
        String(32), nullable=False, default="system_anomaly"
    )
    severity: Mapped[str] = mapped_column(String(16), nullable=False)
    materiality: Mapped[str] = mapped_column(
        String(16), nullable=False, default="standard"
    )
    impact_amount: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="open")
    assignee_membership_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    ageing_started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        server_default=text("timezone('UTC', now())"),
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)


class InvestigationRecord(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Advisory AI-assisted analysis and human findings for an exception."""

    __tablename__ = "investigation_records"
    __table_args__ = (
        UniqueConstraint("firm_id", "id", name="firm_id_id"),
        ForeignKeyConstraint(
            ["firm_id", "exception_id"],
            ["exceptions.firm_id", "exceptions.id"],
            ondelete="RESTRICT",
            name="fk_inv_exception",
        ),
        ForeignKeyConstraint(
            ["firm_id", "investigated_by_membership_id"],
            ["firm_memberships.firm_id", "firm_memberships.id"],
            ondelete="SET NULL",
            name="fk_inv_actor",
        ),
        CheckConstraint(
            "untrusted_input_isolated = TRUE",
            name="untrusted_input_isolated_required",
        ),
        CheckConstraint(
            "is_ai_advisory = TRUE",
            name="ai_strictly_advisory",
        ),
        CheckConstraint(
            "ai_confidence IN ('low', 'medium', 'high') OR ai_confidence IS NULL",
            name="ai_confidence_valid",
        ),
        Index("ix_inv_firm_exception", "firm_id", "exception_id"),
    )

    firm_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    exception_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    source_provenance: Mapped[str] = mapped_column(String(64), nullable=False)
    untrusted_input_isolated: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True
    )
    is_ai_advisory: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    ai_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    ai_rationale: Mapped[str | None] = mapped_column(Text, nullable=True)
    ai_confidence: Mapped[str | None] = mapped_column(String(16), nullable=True)
    ai_confidence_basis: Mapped[str | None] = mapped_column(Text, nullable=True)
    human_findings: Mapped[str | None] = mapped_column(Text, nullable=True)
    investigated_by_membership_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    investigated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class Document(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Metadata and cryptographic integrity descriptors for stored evidence files."""

    __tablename__ = "documents"
    __table_args__ = (
        UniqueConstraint("firm_id", "id", name="firm_id_id"),
        UniqueConstraint("firm_id", "storage_key", name="firm_storage_key"),
        ForeignKeyConstraint(
            ["firm_id", "client_id"],
            ["clients.firm_id", "clients.id"],
            ondelete="RESTRICT",
            name="fk_doc_client",
        ),
        ForeignKeyConstraint(
            ["firm_id", "period_id"],
            ["accounting_periods.firm_id", "accounting_periods.id"],
            ondelete="RESTRICT",
            name="fk_doc_period",
        ),
        ForeignKeyConstraint(
            ["firm_id", "uploaded_by_membership_id"],
            ["firm_memberships.firm_id", "firm_memberships.id"],
            ondelete="RESTRICT",
            name="fk_doc_uploader",
        ),
        ForeignKeyConstraint(
            ["firm_id", "retention_policy_id"],
            ["retention_policies.firm_id", "retention_policies.id"],
            ondelete="RESTRICT",
            name="fk_doc_retention",
        ),
        CheckConstraint(
            "storage_backend IN ('configurable_fs', 's3_compatible', 'azure_blob', 'gcs')",
            name="storage_backend_valid",
        ),
        CheckConstraint("byte_size > 0", name="byte_size_positive"),
        CheckConstraint(
            "sha256_digest ~ '^[0-9a-f]{64}$'",
            name="sha256_hex_valid",
        ),
        CheckConstraint(
            "processing_status IN ('registered', 'validated', 'queued', 'processing', 'processed', 'failed', 'archived')",
            name="processing_status_valid",
        ),
        CheckConstraint(
            "document_category IN ('bank_statement', 'sales_invoice', 'purchase_invoice', 'credit_note', 'debit_note', 'receipt', 'payroll', 'expense_statement', 'general_ledger_export', 'payment_gateway_statement', 'supporting_evidence')",
            name="document_category_valid",
        ),
        CheckConstraint(
            "scan_status IN ('pending', 'clean', 'infected', 'scan_unavailable', 'failed')",
            name="scan_status_valid",
        ),
        CheckConstraint("page_count IS NULL OR page_count >= 1", name="page_count_positive"),
        Index("ix_documents_firm_client", "firm_id", "client_id", "period_id"),
    )

    firm_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    client_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    period_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    storage_backend: Mapped[str] = mapped_column(
        String(32), nullable=False, default="configurable_fs"
    )
    storage_key: Mapped[str] = mapped_column(String(512), nullable=False)
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    mime_type: Mapped[str] = mapped_column(String(128), nullable=False)
    byte_size: Mapped[int] = mapped_column(BigInteger, nullable=False)
    sha256_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    encryption_key_id: Mapped[str] = mapped_column(String(128), nullable=False)
    encryption_algo: Mapped[str] = mapped_column(
        String(64), nullable=False, default="AES-256-GCM"
    )
    uploaded_by_membership_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False
    )
    retention_policy_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    legal_hold: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    processing_status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="registered",
        server_default=text("'registered'"),
    )
    document_category: Mapped[str] = mapped_column(
        String(40),
        nullable=False,
        default="supporting_evidence",
        server_default=text("'supporting_evidence'"),
    )
    scan_status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="pending",
        server_default=text("'pending'"),
    )
    scan_detail: Mapped[str | None] = mapped_column(String(255), nullable=True)
    page_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class EvidenceLink(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Associates verified documents with exceptions, matches, or investigations."""

    __tablename__ = "evidence_links"
    __table_args__ = (
        ForeignKeyConstraint(
            ["firm_id", "document_id"],
            ["documents.firm_id", "documents.id"],
            ondelete="RESTRICT",
            name="fk_evlink_doc",
        ),
        ForeignKeyConstraint(
            ["firm_id", "exception_id"],
            ["exceptions.firm_id", "exceptions.id"],
            ondelete="RESTRICT",
            name="fk_evlink_exc",
        ),
        ForeignKeyConstraint(
            ["firm_id", "reconciliation_match_id"],
            ["reconciliation_matches.firm_id", "reconciliation_matches.id"],
            ondelete="RESTRICT",
            name="fk_evlink_recon",
        ),
        ForeignKeyConstraint(
            ["firm_id", "investigation_record_id"],
            ["investigation_records.firm_id", "investigation_records.id"],
            ondelete="RESTRICT",
            name="fk_evlink_inv",
        ),
        ForeignKeyConstraint(
            ["firm_id", "transaction_id"],
            ["transactions.firm_id", "transactions.id"],
            ondelete="RESTRICT",
            name="fk_evlink_tx",
        ),
        ForeignKeyConstraint(
            ["firm_id", "linked_by_membership_id"],
            ["firm_memberships.firm_id", "firm_memberships.id"],
            ondelete="RESTRICT",
            name="fk_evlink_actor",
        ),
        CheckConstraint(
            "exception_id IS NOT NULL OR reconciliation_match_id IS NOT NULL OR investigation_record_id IS NOT NULL OR transaction_id IS NOT NULL",
            name="target_required",
        ),
        Index("ix_evlink_firm_doc", "firm_id", "document_id"),
    )

    firm_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    document_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    exception_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    reconciliation_match_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    investigation_record_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    transaction_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    linked_by_membership_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False
    )
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)


class ApprovalDecision(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Explicit human review and sign-off record with separation of duties."""

    __tablename__ = "approval_decisions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["firm_id", "client_id"],
            ["clients.firm_id", "clients.id"],
            ondelete="RESTRICT",
            name="fk_appr_client",
        ),
        ForeignKeyConstraint(
            ["firm_id", "period_id"],
            ["accounting_periods.firm_id", "accounting_periods.id"],
            ondelete="RESTRICT",
            name="fk_appr_period",
        ),
        ForeignKeyConstraint(
            ["firm_id", "exception_id"],
            ["exceptions.firm_id", "exceptions.id"],
            ondelete="RESTRICT",
            name="fk_appr_exc",
        ),
        ForeignKeyConstraint(
            ["firm_id", "ledger_entry_id"],
            ["ledger_entries.firm_id", "ledger_entries.id"],
            ondelete="RESTRICT",
            name="fk_appr_le",
        ),
        ForeignKeyConstraint(
            ["firm_id", "requested_by_membership_id"],
            ["firm_memberships.firm_id", "firm_memberships.id"],
            ondelete="RESTRICT",
            name="fk_appr_requester",
        ),
        ForeignKeyConstraint(
            ["firm_id", "decided_by_membership_id"],
            ["firm_memberships.firm_id", "firm_memberships.id"],
            ondelete="RESTRICT",
            name="fk_appr_decider",
        ),
        CheckConstraint(
            "target_type IN ('exception_resolution', 'ledger_adjustment', 'period_close', 'journal_entry', 'fx_revaluation_run')",
            name="target_type_valid",
        ),
        CheckConstraint(
            "decision_status IN ('pending', 'approved', 'rejected', 'escalated')",
            name="decision_status_valid",
        ),
        CheckConstraint(
            "decision_status = 'pending' OR (decided_by_membership_id IS NOT NULL AND decision_rationale IS NOT NULL AND length(trim(decision_rationale)) > 0)",
            name="decided_requires_actor_and_rationale",
        ),
        CheckConstraint(
            "decided_by_membership_id IS NULL OR decided_by_membership_id <> requested_by_membership_id",
            name="separation_of_duties",
        ),
        Index("ix_appr_firm_status", "firm_id", "decision_status", "period_id"),
    )

    firm_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    client_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    period_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    target_type: Mapped[str] = mapped_column(String(32), nullable=False)
    exception_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    ledger_entry_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    requested_by_membership_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False
    )
    decided_by_membership_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    decision_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="pending"
    )
    decision_rationale: Mapped[str | None] = mapped_column(Text, nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)


class Comment(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Reviewer notes and follow-up dialogue attached to workflow items."""

    __tablename__ = "comments"
    __table_args__ = (
        ForeignKeyConstraint(
            ["firm_id", "author_membership_id"],
            ["firm_memberships.firm_id", "firm_memberships.id"],
            ondelete="RESTRICT",
            name="fk_comment_author",
        ),
        CheckConstraint(
            "target_type IN ('exception', 'investigation', 'reconciliation', 'approval')",
            name="target_type_valid",
        ),
        CheckConstraint("length(trim(body)) > 0", name="body_non_empty"),
        Index("ix_comments_firm_target", "firm_id", "target_type", "target_id"),
    )

    firm_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    target_type: Mapped[str] = mapped_column(String(32), nullable=False)
    target_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    author_membership_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False
    )
    body: Mapped[str] = mapped_column(Text, nullable=False)


class AssignmentRecord(UUIDPrimaryKeyMixin, Base):
    """Explicit ownership assignment history for exceptions."""

    __tablename__ = "assignments"
    __table_args__ = (
        ForeignKeyConstraint(
            ["firm_id", "exception_id"],
            ["exceptions.firm_id", "exceptions.id"],
            ondelete="RESTRICT",
            name="fk_assign_exc",
        ),
        ForeignKeyConstraint(
            ["firm_id", "assigned_to_membership_id"],
            ["firm_memberships.firm_id", "firm_memberships.id"],
            ondelete="SET NULL",
            name="fk_assign_to",
        ),
        ForeignKeyConstraint(
            ["firm_id", "assigned_by_membership_id"],
            ["firm_memberships.firm_id", "firm_memberships.id"],
            ondelete="RESTRICT",
            name="fk_assign_by",
        ),
        Index("ix_assignments_firm_exc", "firm_id", "exception_id", "assigned_at"),
    )

    firm_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    exception_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    assigned_to_membership_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    assigned_by_membership_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False
    )
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    assigned_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        server_default=text("timezone('UTC', now())"),
    )
