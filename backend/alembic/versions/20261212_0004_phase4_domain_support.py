"""Phase 4 domain support: document processing status, transaction evidence links, idempotency registry.

Revision ID: 20261212_0004
Revises: 20261212_0003
Create Date: 2026-12-12 23:35:00+00:00
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "20261212_0004"
down_revision: Union[str, None] = "20261212_0003"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 1. Document processing status tracking (backward-compatible default)
    op.add_column(
        "documents",
        sa.Column(
            "processing_status",
            sa.String(length=32),
            server_default=sa.text("'registered'"),
            nullable=False,
        ),
    )
    op.create_check_constraint(
        "ck_documents_processing_status_valid",
        "documents",
        "processing_status IN ('registered', 'validated', 'archived')",
    )

    # 2. Associate evidence_links directly with transactions as well as exceptions/matches/investigations
    op.add_column(
        "evidence_links",
        sa.Column("transaction_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_foreign_key(
        "fk_evlink_tx",
        "evidence_links",
        "transactions",
        ["firm_id", "transaction_id"],
        ["firm_id", "id"],
        ondelete="RESTRICT",
    )
    op.drop_constraint("ck_evidence_links_target_required", "evidence_links", type_="check")
    op.create_check_constraint(
        "ck_evidence_links_target_required",
        "evidence_links",
        "exception_id IS NOT NULL OR reconciliation_match_id IS NOT NULL OR investigation_record_id IS NOT NULL OR transaction_id IS NOT NULL",
    )
    op.create_index(
        "ix_evlink_firm_tx",
        "evidence_links",
        ["firm_id", "transaction_id"],
    )

    # 3. Tenant-scoped idempotency registry (FORCE RLS)
    op.create_table(
        "idempotency_records",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("firm_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("operation", sa.String(length=80), nullable=False),
        sa.Column("idempotency_key", sa.String(length=160), nullable=False),
        sa.Column("request_hash", sa.String(length=64), nullable=False),
        sa.Column("resource_type", sa.String(length=64), nullable=False),
        sa.Column("resource_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("status_code", sa.Integer(), nullable=False),
        sa.Column("response_payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("timezone('UTC', now())"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "request_hash ~ '^[0-9a-f]{64}$'",
            name="ck_idempotency_records_request_hash_sha256",
        ),
        sa.CheckConstraint(
            "status_code >= 100 AND status_code < 600",
            name="ck_idempotency_records_status_code_valid",
        ),
        sa.ForeignKeyConstraint(
            ["firm_id"],
            ["firms.id"],
            name="fk_idempotency_records_firm_id_firms",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_idempotency_records"),
        sa.UniqueConstraint(
            "firm_id",
            "operation",
            "idempotency_key",
            name="uq_idempotency_records_firm_operation_key",
        ),
    )
    op.create_index(
        "ix_idempotency_firm_expires",
        "idempotency_records",
        ["firm_id", "expires_at"],
    )

    op.execute("ALTER TABLE idempotency_records ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE idempotency_records FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY rls_idempotency_records_tenant_isolation ON idempotency_records
        FOR ALL
        USING (firm_id = NULLIF(current_setting('app.current_firm_id', true), '')::uuid)
        WITH CHECK (firm_id = NULLIF(current_setting('app.current_firm_id', true), '')::uuid);
        """
    )

    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'clientvault_app') THEN
                GRANT SELECT, INSERT, UPDATE ON idempotency_records TO clientvault_app;
            END IF;
        END $$;
        """
    )


def downgrade() -> None:
    op.execute("DROP POLICY IF EXISTS rls_idempotency_records_tenant_isolation ON idempotency_records")
    op.drop_table("idempotency_records")

    op.drop_index("ix_evlink_firm_tx", table_name="evidence_links")
    op.drop_constraint("ck_evidence_links_target_required", "evidence_links", type_="check")
    op.create_check_constraint(
        "ck_evidence_links_target_required",
        "evidence_links",
        "exception_id IS NOT NULL OR reconciliation_match_id IS NOT NULL OR investigation_record_id IS NOT NULL",
    )
    op.drop_constraint("fk_evlink_tx", "evidence_links", type_="foreignkey")
    op.drop_column("evidence_links", "transaction_id")

    op.drop_constraint("ck_documents_processing_status_valid", "documents", type_="check")
    op.drop_column("documents", "processing_status")
