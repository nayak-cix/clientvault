"""Phase 1 RAG knowledge indexing, hybrid retrieval chunks, accounting policies, and ABAC ORM models."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Double,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TSVECTOR, UUID
from sqlalchemy.orm import Mapped, mapped_column

from ..base import Base, CreatedAtMixin, TimestampMixin, UUIDPrimaryKeyMixin


class AccountingPolicy(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Tenant-scoped accounting policy record indexed for contextual RAG retrieval."""

    __tablename__ = "accounting_policies"
    __table_args__ = (
        UniqueConstraint("firm_id", "id", name="firm_id_id"),
        UniqueConstraint("firm_id", "policy_code", "version", name="firm_code_version"),
        ForeignKeyConstraint(
            ["firm_id"], ["firms.id"], ondelete="RESTRICT", name="fk_accpol_firm"
        ),
        ForeignKeyConstraint(
            ["firm_id", "client_id"],
            ["clients.firm_id", "clients.id"],
            ondelete="RESTRICT",
            name="fk_accpol_client",
        ),
        ForeignKeyConstraint(
            ["firm_id", "created_by_membership_id"],
            ["firm_memberships.firm_id", "firm_memberships.id"],
            ondelete="SET NULL",
            name="fk_accpol_creator",
        ),
        CheckConstraint(
            "category IN ('revenue_recognition', 'expense_classification', 'reconciliation_threshold', 'close_procedure', 'approval_matrix', 'tax_compliance', 'general')",
            name="category_valid",
        ),
        CheckConstraint(
            "status IN ('draft', 'active', 'superseded', 'archived')",
            name="status_valid",
        ),
        CheckConstraint(
            "sensitivity_level IN ('standard', 'restricted', 'confidential')",
            name="sensitivity_valid",
        ),
        CheckConstraint("version >= 1", name="version_positive"),
        Index("ix_accpol_firm_status", "firm_id", "status", "client_id"),
    )

    firm_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    client_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    policy_code: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    category: Mapped[str] = mapped_column(String(64), nullable=False, default="general")
    content_text: Mapped[str] = mapped_column(Text, nullable=False)
    effective_from: Mapped[date | None] = mapped_column(Date, nullable=True)
    effective_to: Mapped[date | None] = mapped_column(Date, nullable=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="active")
    sensitivity_level: Mapped[str] = mapped_column(
        String(24), nullable=False, default="standard"
    )
    allowed_roles: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    created_by_membership_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )


class ClientAccessGrant(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """ABAC membership-to-client access grant restricting non-admin document retrieval."""

    __tablename__ = "client_access_grants"
    __table_args__ = (
        UniqueConstraint("firm_id", "membership_id", "client_id", name="firm_member_client"),
        ForeignKeyConstraint(
            ["firm_id"], ["firms.id"], ondelete="RESTRICT", name="fk_cag_firm"
        ),
        ForeignKeyConstraint(
            ["firm_id", "membership_id"],
            ["firm_memberships.firm_id", "firm_memberships.id"],
            ondelete="CASCADE",
            name="fk_cag_membership",
        ),
        ForeignKeyConstraint(
            ["firm_id", "client_id"],
            ["clients.firm_id", "clients.id"],
            ondelete="RESTRICT",
            name="fk_cag_client",
        ),
        ForeignKeyConstraint(
            ["firm_id", "granted_by_membership_id"],
            ["firm_memberships.firm_id", "firm_memberships.id"],
            ondelete="SET NULL",
            name="fk_cag_grantor",
        ),
        CheckConstraint(
            "access_level IN ('read', 'investigate', 'approve')",
            name="access_level_valid",
        ),
        Index("ix_cag_firm_member", "firm_id", "membership_id"),
    )

    firm_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    membership_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    client_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    access_level: Mapped[str] = mapped_column(String(24), nullable=False, default="read")
    granted_by_membership_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )


class RagDocument(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Indexed source record with provenance, content hash, and ABAC access controls."""

    __tablename__ = "rag_documents"
    __table_args__ = (
        UniqueConstraint("firm_id", "id", name="firm_id_id"),
        UniqueConstraint("firm_id", "source_type", "source_id", name="firm_source"),
        ForeignKeyConstraint(
            ["firm_id"], ["firms.id"], ondelete="RESTRICT", name="fk_ragdoc_firm"
        ),
        ForeignKeyConstraint(
            ["firm_id", "client_id"],
            ["clients.firm_id", "clients.id"],
            ondelete="RESTRICT",
            name="fk_ragdoc_client",
        ),
        ForeignKeyConstraint(
            ["firm_id", "period_id"],
            ["accounting_periods.firm_id", "accounting_periods.id"],
            ondelete="RESTRICT",
            name="fk_ragdoc_period",
        ),
        CheckConstraint(
            "source_type IN ('invoice', 'document', 'vendor_customer', 'accounting_policy', 'reconciliation_case', 'exception', 'close_record', 'audit_event')",
            name="source_type_valid",
        ),
        CheckConstraint(
            "sensitivity_level IN ('standard', 'restricted', 'confidential')",
            name="sensitivity_valid",
        ),
        CheckConstraint(
            "sync_status IN ('pending', 'indexed', 'deleted', 'failed')",
            name="sync_status_valid",
        ),
        CheckConstraint("content_hash ~ '^[0-9a-f]{64}$'", name="content_hash_sha256"),
        Index("ix_rag_docs_firm_source", "firm_id", "source_type", "sync_status"),
        Index("ix_rag_docs_firm_client", "firm_id", "client_id", "sync_status"),
    )

    firm_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    client_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    period_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    source_type: Mapped[str] = mapped_column(String(40), nullable=False)
    source_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    normalized_text: Mapped[str] = mapped_column(Text, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    sensitivity_level: Mapped[str] = mapped_column(
        String(24), nullable=False, default="standard"
    )
    allowed_roles: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    allowed_membership_ids: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    sync_status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="indexed"
    )
    source_updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class RagChunk(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Chunked financial knowledge unit with native TSVECTOR (GIN) and dense embedding array."""

    __tablename__ = "rag_chunks"
    __table_args__ = (
        UniqueConstraint(
            "firm_id", "rag_document_id", "chunk_index", name="firm_doc_chunk"
        ),
        ForeignKeyConstraint(
            ["firm_id"], ["firms.id"], ondelete="RESTRICT", name="fk_ragchunk_firm"
        ),
        ForeignKeyConstraint(
            ["firm_id", "rag_document_id"],
            ["rag_documents.firm_id", "rag_documents.id"],
            ondelete="CASCADE",
            name="fk_ragchunk_doc",
        ),
        CheckConstraint("chunk_index >= 0", name="chunk_index_non_negative"),
        CheckConstraint("token_count >= 0", name="token_count_non_negative"),
        CheckConstraint("embedding_dim >= 1", name="embedding_dim_positive"),
        CheckConstraint("content_hash ~ '^[0-9a-f]{64}$'", name="content_hash_sha256"),
        Index(
            "ix_rag_chunks_search_tsv",
            "search_tsv",
            postgresql_using="gin",
        ),
        Index(
            "ix_rag_chunks_firm_source",
            "firm_id",
            "source_type",
            "client_id",
            "embedding_dim",
        ),
    )

    firm_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    rag_document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False
    )
    client_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    period_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    source_type: Mapped[str] = mapped_column(String(40), nullable=False)
    source_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    content_text: Mapped[str] = mapped_column(Text, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    token_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    search_tsv: Mapped[Any] = mapped_column(TSVECTOR, nullable=False)
    embedding_provider: Mapped[str] = mapped_column(String(64), nullable=False)
    embedding_model: Mapped[str] = mapped_column(String(128), nullable=False)
    embedding_dim: Mapped[int] = mapped_column(Integer, nullable=False)
    embedding_vector: Mapped[list[float]] = mapped_column(
        ARRAY(Double), nullable=False
    )


class RagRetrievalLog(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Append-only retrieval telemetry and citation trace (no raw sensitive query text stored)."""

    __tablename__ = "rag_retrieval_logs"
    __table_args__ = (
        ForeignKeyConstraint(
            ["firm_id"], ["firms.id"], ondelete="RESTRICT", name="fk_raglog_firm"
        ),
        ForeignKeyConstraint(
            ["firm_id", "actor_membership_id"],
            ["firm_memberships.firm_id", "firm_memberships.id"],
            ondelete="SET NULL",
            name="fk_raglog_actor",
        ),
        CheckConstraint("query_hash ~ '^[0-9a-f]{64}$'", name="query_hash_sha256"),
        CheckConstraint("top_k >= 1", name="top_k_positive"),
        CheckConstraint("retrieved_count >= 0", name="retrieved_count_non_negative"),
        CheckConstraint("latency_ms >= 0", name="latency_ms_non_negative"),
        Index("ix_rag_logs_firm_created", "firm_id", "created_at"),
    )

    firm_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    actor_membership_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    query_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    source_types: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    client_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    top_k: Mapped[int] = mapped_column(Integer, nullable=False)
    retrieved_count: Mapped[int] = mapped_column(Integer, nullable=False)
    top_score: Mapped[Decimal | None] = mapped_column(Numeric(6, 4), nullable=True)
    confidence_passed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    retrieved_chunk_ids: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    latency_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
