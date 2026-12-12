"""Phase 5 AI Document Intelligence, OCR Provenance, Review, and Advisory Analysis ORM models."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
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


class DocumentOcrResult(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Immutable page- and block-level OCR artifact linked to a validated Document."""

    __tablename__ = "document_ocr_results"
    __table_args__ = (
        UniqueConstraint("firm_id", "id", name="firm_id_id"),
        ForeignKeyConstraint(
            ["firm_id"], ["firms.id"], ondelete="RESTRICT", name="fk_ocr_firm"
        ),
        ForeignKeyConstraint(
            ["firm_id", "document_id"],
            ["documents.firm_id", "documents.id"],
            ondelete="RESTRICT",
            name="fk_ocr_document",
        ),
        ForeignKeyConstraint(
            ["background_job_id"],
            ["background_jobs.id"],
            ondelete="SET NULL",
            name="fk_ocr_job",
        ),
        CheckConstraint("status IN ('completed', 'failed')", name="status_valid"),
        CheckConstraint("page_count >= 1", name="page_count_positive"),
        CheckConstraint(
            "average_confidence IS NULL OR (average_confidence >= 0 AND average_confidence <= 1)",
            name="avg_confidence_bounds",
        ),
        CheckConstraint("raw_text_hash ~ '^[0-9a-f]{64}$'", name="raw_text_hash_sha256"),
        Index("ix_ocr_firm_doc", "firm_id", "document_id", "created_at"),
    )

    firm_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    document_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    background_job_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    provider_name: Mapped[str] = mapped_column(String(64), nullable=False)
    provider_version: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="completed")
    page_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    average_confidence: Mapped[Decimal | None] = mapped_column(
        Numeric(5, 4), nullable=True
    )
    raw_text_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    normalized_pages: Mapped[list] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    warnings: Mapped[list] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    processing_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class ExtractionRun(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Structured financial extraction execution record with frozen original AI snapshot."""

    __tablename__ = "extraction_runs"
    __table_args__ = (
        UniqueConstraint("firm_id", "id", name="firm_id_id"),
        ForeignKeyConstraint(
            ["firm_id"], ["firms.id"], ondelete="RESTRICT", name="fk_extrun_firm"
        ),
        ForeignKeyConstraint(
            ["firm_id", "document_id"],
            ["documents.firm_id", "documents.id"],
            ondelete="RESTRICT",
            name="fk_extrun_document",
        ),
        ForeignKeyConstraint(
            ["firm_id", "ocr_result_id"],
            ["document_ocr_results.firm_id", "document_ocr_results.id"],
            ondelete="RESTRICT",
            name="fk_extrun_ocr",
        ),
        ForeignKeyConstraint(
            ["background_job_id"],
            ["background_jobs.id"],
            ondelete="SET NULL",
            name="fk_extrun_job",
        ),
        ForeignKeyConstraint(
            ["firm_id", "created_by_membership_id"],
            ["firm_memberships.firm_id", "firm_memberships.id"],
            ondelete="SET NULL",
            name="fk_extrun_creator",
        ),
        ForeignKeyConstraint(
            ["firm_id", "reviewed_by_membership_id"],
            ["firm_memberships.firm_id", "firm_memberships.id"],
            ondelete="SET NULL",
            name="fk_extrun_reviewer",
        ),
        CheckConstraint(
            "status IN ('queued', 'processing', 'extracted', 'validation_failed', 'needs_review', 'approved', 'rejected', 'failed')",
            name="status_valid",
        ),
        CheckConstraint(
            "extraction_method IN ('deterministic_parser', 'llm_structured', 'hybrid')",
            name="method_valid",
        ),
        CheckConstraint(
            "untrusted_input_isolated = TRUE", name="untrusted_input_isolated_required"
        ),
        CheckConstraint(
            "ocr_confidence IS NULL OR (ocr_confidence >= 0 AND ocr_confidence <= 1)",
            name="ocr_conf_bounds",
        ),
        CheckConstraint(
            "extraction_confidence IS NULL OR (extraction_confidence >= 0 AND extraction_confidence <= 1)",
            name="ext_conf_bounds",
        ),
        Index("ix_extrun_firm_doc_status", "firm_id", "document_id", "status"),
    )

    firm_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    document_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    ocr_result_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    background_job_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    document_category: Mapped[str] = mapped_column(String(40), nullable=False)
    provider_name: Mapped[str] = mapped_column(String(64), nullable=False)
    model_name: Mapped[str] = mapped_column(String(128), nullable=False)
    model_version: Mapped[str] = mapped_column(String(64), nullable=False)
    prompt_version: Mapped[str] = mapped_column(String(32), nullable=False)
    schema_version: Mapped[str] = mapped_column(String(32), nullable=False)
    extraction_method: Mapped[str] = mapped_column(
        String(32), nullable=False, default="deterministic_parser"
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="queued")
    ocr_confidence: Mapped[Decimal | None] = mapped_column(Numeric(5, 4), nullable=True)
    extraction_confidence: Mapped[Decimal | None] = mapped_column(
        Numeric(5, 4), nullable=True
    )
    validation_passed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    validation_summary: Mapped[dict] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    confidence_breakdown: Mapped[dict] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    extracted_payload: Mapped[dict] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    effective_payload: Mapped[dict] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    untrusted_input_isolated: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("TRUE")
    )
    requires_human_review: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("TRUE")
    )
    created_by_membership_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    reviewed_by_membership_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    review_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)


class ExtractedField(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Append-only field-level extraction provenance referencing source page and snippet."""

    __tablename__ = "extracted_fields"
    __table_args__ = (
        UniqueConstraint("firm_id", "id", name="firm_id_id"),
        ForeignKeyConstraint(
            ["firm_id"], ["firms.id"], ondelete="RESTRICT", name="fk_extfield_firm"
        ),
        ForeignKeyConstraint(
            ["firm_id", "extraction_run_id"],
            ["extraction_runs.firm_id", "extraction_runs.id"],
            ondelete="RESTRICT",
            name="fk_extfield_run",
        ),
        ForeignKeyConstraint(
            ["firm_id", "document_id"],
            ["documents.firm_id", "documents.id"],
            ondelete="RESTRICT",
            name="fk_extfield_doc",
        ),
        CheckConstraint(
            "validation_status IN ('valid', 'warning', 'failed', 'missing')",
            name="validation_status_valid",
        ),
        CheckConstraint(
            "currency IS NULL OR currency ~ '^[A-Z]{3}$'",
            name="currency_iso4217",
        ),
        Index("ix_extfield_firm_run", "firm_id", "extraction_run_id"),
    )

    firm_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    extraction_run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False
    )
    document_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    field_path: Mapped[str] = mapped_column(String(128), nullable=False)
    field_label: Mapped[str] = mapped_column(String(128), nullable=False)
    raw_value_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    normalized_value_json: Mapped[dict | list | str | int | float | bool | None] = mapped_column(
        JSONB, nullable=True
    )
    value_type: Mapped[str] = mapped_column(String(32), nullable=False)
    currency: Mapped[str | None] = mapped_column(String(3), nullable=True)
    page_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source_snippet: Mapped[str | None] = mapped_column(Text, nullable=True)
    bounding_box: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    extraction_method: Mapped[str] = mapped_column(String(32), nullable=False)
    ocr_confidence: Mapped[Decimal | None] = mapped_column(Numeric(5, 4), nullable=True)
    extraction_confidence: Mapped[Decimal | None] = mapped_column(
        Numeric(5, 4), nullable=True
    )
    validation_status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="valid"
    )
    validation_message: Mapped[str | None] = mapped_column(Text, nullable=True)


class ExtractionCorrection(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Append-only human correction record preserving original AI extraction output."""

    __tablename__ = "extraction_corrections"
    __table_args__ = (
        ForeignKeyConstraint(
            ["firm_id"], ["firms.id"], ondelete="RESTRICT", name="fk_extcorr_firm"
        ),
        ForeignKeyConstraint(
            ["firm_id", "extraction_run_id"],
            ["extraction_runs.firm_id", "extraction_runs.id"],
            ondelete="RESTRICT",
            name="fk_extcorr_run",
        ),
        ForeignKeyConstraint(
            ["firm_id", "extracted_field_id"],
            ["extracted_fields.firm_id", "extracted_fields.id"],
            ondelete="RESTRICT",
            name="fk_extcorr_field",
        ),
        ForeignKeyConstraint(
            ["firm_id", "corrected_by_membership_id"],
            ["firm_memberships.firm_id", "firm_memberships.id"],
            ondelete="RESTRICT",
            name="fk_extcorr_actor",
        ),
        Index("ix_extcorr_firm_run", "firm_id", "extraction_run_id", "created_at"),
    )

    firm_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    extraction_run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False
    )
    extracted_field_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    field_path: Mapped[str] = mapped_column(String(128), nullable=False)
    original_value_json: Mapped[dict | list | str | int | float | bool | None] = mapped_column(
        JSONB, nullable=True
    )
    corrected_value_json: Mapped[dict | list | str | int | float | bool | None] = mapped_column(
        JSONB, nullable=True
    )
    correction_reason: Mapped[str] = mapped_column(Text, nullable=False)
    corrected_by_membership_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False
    )


class AiAnalysisResult(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Strictly advisory AI exception-intelligence & reconciliation assistance artifact."""

    __tablename__ = "ai_analysis_results"
    __table_args__ = (
        ForeignKeyConstraint(
            ["firm_id"], ["firms.id"], ondelete="RESTRICT", name="fk_aianalysis_firm"
        ),
        ForeignKeyConstraint(
            ["firm_id", "client_id"],
            ["clients.firm_id", "clients.id"],
            ondelete="RESTRICT",
            name="fk_aianalysis_client",
        ),
        ForeignKeyConstraint(
            ["firm_id", "period_id"],
            ["accounting_periods.firm_id", "accounting_periods.id"],
            ondelete="RESTRICT",
            name="fk_aianalysis_period",
        ),
        ForeignKeyConstraint(
            ["firm_id", "created_by_membership_id"],
            ["firm_memberships.firm_id", "firm_memberships.id"],
            ondelete="SET NULL",
            name="fk_aianalysis_creator",
        ),
        ForeignKeyConstraint(
            ["firm_id", "reviewed_by_membership_id"],
            ["firm_memberships.firm_id", "firm_memberships.id"],
            ondelete="SET NULL",
            name="fk_aianalysis_reviewer",
        ),
        CheckConstraint(
            "analysis_kind IN ('exception_intelligence', 'reconciliation_assistance')",
            name="analysis_kind_valid",
        ),
        CheckConstraint("advisory_only = TRUE", name="advisory_only_required"),
        CheckConstraint(
            "untrusted_input_isolated = TRUE", name="untrusted_input_isolated_required"
        ),
        CheckConstraint(
            "review_status IN ('pending_review', 'acknowledged', 'dismissed')",
            name="review_status_valid",
        ),
        Index(
            "ix_aianalysis_firm_client_kind",
            "firm_id",
            "client_id",
            "analysis_kind",
            "created_at",
        ),
    )

    firm_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    client_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    period_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    analysis_kind: Mapped[str] = mapped_column(String(40), nullable=False)
    target_entity_type: Mapped[str] = mapped_column(String(64), nullable=False)
    target_entity_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    provider_name: Mapped[str] = mapped_column(String(64), nullable=False)
    model_name: Mapped[str] = mapped_column(String(128), nullable=False)
    prompt_version: Mapped[str] = mapped_column(String(32), nullable=False)
    advisory_only: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("TRUE")
    )
    untrusted_input_isolated: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("TRUE")
    )
    deterministic_findings: Mapped[list] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    ai_hypotheses: Mapped[list] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    candidate_matches: Mapped[list] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    evidence_refs: Mapped[list] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    review_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="pending_review"
    )
    created_by_membership_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    reviewed_by_membership_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
