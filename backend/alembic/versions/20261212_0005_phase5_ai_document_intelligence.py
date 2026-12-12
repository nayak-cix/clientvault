"""Phase 5 AI document intelligence, OCR provenance, review, and advisory analysis.

Revision ID: 20261212_0005
Revises: 20261212_0004
Create Date: 2026-12-12 23:55:00+00:00
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "20261212_0005"
down_revision: Union[str, None] = "20261212_0004"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_IMMUTABLE_TABLES = (
    "document_ocr_results",
    "extracted_fields",
    "extraction_corrections",
)

_ALL_P5_TABLES = (
    "document_ocr_results",
    "extraction_runs",
    "extracted_fields",
    "extraction_corrections",
    "ai_analysis_results",
)


def upgrade() -> None:
    # 1. Extend documents for ingestion category, AV scan gate, page tracking, and pipeline statuses
    op.add_column(
        "documents",
        sa.Column(
            "document_category",
            sa.String(length=40),
            server_default=sa.text("'supporting_evidence'"),
            nullable=False,
        ),
    )
    op.add_column(
        "documents",
        sa.Column(
            "scan_status",
            sa.String(length=32),
            server_default=sa.text("'pending'"),
            nullable=False,
        ),
    )
    op.add_column(
        "documents",
        sa.Column("scan_detail", sa.String(length=255), nullable=True),
    )
    op.add_column(
        "documents",
        sa.Column("page_count", sa.Integer(), nullable=True),
    )
    op.drop_constraint("ck_documents_processing_status_valid", "documents", type_="check")
    op.create_check_constraint(
        "ck_documents_processing_status_valid",
        "documents",
        "processing_status IN ('registered', 'validated', 'queued', 'processing', 'processed', 'failed', 'archived')",
    )
    op.create_check_constraint(
        "ck_documents_document_category_valid",
        "documents",
        "document_category IN ('bank_statement', 'sales_invoice', 'purchase_invoice', 'credit_note', 'debit_note', 'receipt', 'payroll', 'expense_statement', 'general_ledger_export', 'payment_gateway_statement', 'supporting_evidence')",
    )
    op.create_check_constraint(
        "ck_documents_scan_status_valid",
        "documents",
        "scan_status IN ('pending', 'clean', 'infected', 'scan_unavailable', 'failed')",
    )
    op.create_check_constraint(
        "ck_documents_page_count_positive",
        "documents",
        "page_count IS NULL OR page_count >= 1",
    )

    # 2. document_ocr_results (immutable provenance)
    op.create_table(
        "document_ocr_results",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("firm_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("document_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("background_job_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("provider_name", sa.String(length=64), nullable=False),
        sa.Column("provider_version", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("page_count", sa.Integer(), nullable=False),
        sa.Column("average_confidence", sa.Numeric(precision=5, scale=4), nullable=True),
        sa.Column("raw_text_hash", sa.String(length=64), nullable=False),
        sa.Column("normalized_pages", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("warnings", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("processing_ms", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("timezone('UTC', now())"), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_document_ocr_results"),
        sa.UniqueConstraint("firm_id", "id", name="uq_document_ocr_results_firm_id_id"),
        sa.ForeignKeyConstraint(["firm_id"], ["firms.id"], ondelete="RESTRICT", name="fk_ocr_firm"),
        sa.ForeignKeyConstraint(["firm_id", "document_id"], ["documents.firm_id", "documents.id"], ondelete="RESTRICT", name="fk_ocr_document"),
        sa.ForeignKeyConstraint(["background_job_id"], ["background_jobs.id"], ondelete="SET NULL", name="fk_ocr_job"),
        sa.CheckConstraint("status IN ('completed', 'failed')", name="ck_document_ocr_results_status_valid"),
        sa.CheckConstraint("page_count >= 1", name="ck_document_ocr_results_page_count_positive"),
        sa.CheckConstraint("average_confidence IS NULL OR (average_confidence >= 0 AND average_confidence <= 1)", name="ck_document_ocr_results_avg_confidence_bounds"),
        sa.CheckConstraint("raw_text_hash ~ '^[0-9a-f]{64}$'", name="ck_document_ocr_results_raw_text_hash_sha256"),
    )
    op.create_index("ix_ocr_firm_doc", "document_ocr_results", ["firm_id", "document_id", "created_at"])

    # 3. extraction_runs (versioned workflow, frozen extracted_payload)
    op.create_table(
        "extraction_runs",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("firm_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("document_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("ocr_result_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("background_job_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("document_category", sa.String(length=40), nullable=False),
        sa.Column("provider_name", sa.String(length=64), nullable=False),
        sa.Column("model_name", sa.String(length=128), nullable=False),
        sa.Column("model_version", sa.String(length=64), nullable=False),
        sa.Column("prompt_version", sa.String(length=32), nullable=False),
        sa.Column("schema_version", sa.String(length=32), nullable=False),
        sa.Column("extraction_method", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("ocr_confidence", sa.Numeric(precision=5, scale=4), nullable=True),
        sa.Column("extraction_confidence", sa.Numeric(precision=5, scale=4), nullable=True),
        sa.Column("validation_passed", sa.Boolean(), nullable=False),
        sa.Column("validation_summary", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("confidence_breakdown", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("extracted_payload", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("effective_payload", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("untrusted_input_isolated", sa.Boolean(), server_default=sa.text("TRUE"), nullable=False),
        sa.Column("requires_human_review", sa.Boolean(), server_default=sa.text("TRUE"), nullable=False),
        sa.Column("created_by_membership_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("reviewed_by_membership_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("review_notes", sa.Text(), nullable=True),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("timezone('UTC', now())"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("timezone('UTC', now())"), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_extraction_runs"),
        sa.UniqueConstraint("firm_id", "id", name="uq_extraction_runs_firm_id_id"),
        sa.ForeignKeyConstraint(["firm_id"], ["firms.id"], ondelete="RESTRICT", name="fk_extrun_firm"),
        sa.ForeignKeyConstraint(["firm_id", "document_id"], ["documents.firm_id", "documents.id"], ondelete="RESTRICT", name="fk_extrun_document"),
        sa.ForeignKeyConstraint(["firm_id", "ocr_result_id"], ["document_ocr_results.firm_id", "document_ocr_results.id"], ondelete="RESTRICT", name="fk_extrun_ocr"),
        sa.ForeignKeyConstraint(["background_job_id"], ["background_jobs.id"], ondelete="SET NULL", name="fk_extrun_job"),
        sa.ForeignKeyConstraint(["firm_id", "created_by_membership_id"], ["firm_memberships.firm_id", "firm_memberships.id"], ondelete="SET NULL", name="fk_extrun_creator"),
        sa.ForeignKeyConstraint(["firm_id", "reviewed_by_membership_id"], ["firm_memberships.firm_id", "firm_memberships.id"], ondelete="SET NULL", name="fk_extrun_reviewer"),
        sa.CheckConstraint("status IN ('queued', 'processing', 'extracted', 'validation_failed', 'needs_review', 'approved', 'rejected', 'failed')", name="ck_extraction_runs_status_valid"),
        sa.CheckConstraint("extraction_method IN ('deterministic_parser', 'llm_structured', 'hybrid')", name="ck_extraction_runs_method_valid"),
        sa.CheckConstraint("untrusted_input_isolated = TRUE", name="ck_extraction_runs_untrusted_input_isolated_required"),
        sa.CheckConstraint("ocr_confidence IS NULL OR (ocr_confidence >= 0 AND ocr_confidence <= 1)", name="ck_extraction_runs_ocr_conf_bounds"),
        sa.CheckConstraint("extraction_confidence IS NULL OR (extraction_confidence >= 0 AND extraction_confidence <= 1)", name="ck_extraction_runs_ext_conf_bounds"),
    )
    op.create_index("ix_extrun_firm_doc_status", "extraction_runs", ["firm_id", "document_id", "status"])

    # 4. extracted_fields (append-only field provenance)
    op.create_table(
        "extracted_fields",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("firm_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("extraction_run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("document_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("field_path", sa.String(length=128), nullable=False),
        sa.Column("field_label", sa.String(length=128), nullable=False),
        sa.Column("raw_value_text", sa.Text(), nullable=True),
        sa.Column("normalized_value_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("value_type", sa.String(length=32), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=True),
        sa.Column("page_number", sa.Integer(), nullable=True),
        sa.Column("source_snippet", sa.Text(), nullable=True),
        sa.Column("bounding_box", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("extraction_method", sa.String(length=32), nullable=False),
        sa.Column("ocr_confidence", sa.Numeric(precision=5, scale=4), nullable=True),
        sa.Column("extraction_confidence", sa.Numeric(precision=5, scale=4), nullable=True),
        sa.Column("validation_status", sa.String(length=24), nullable=False),
        sa.Column("validation_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("timezone('UTC', now())"), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_extracted_fields"),
        sa.UniqueConstraint("firm_id", "id", name="uq_extracted_fields_firm_id_id"),
        sa.ForeignKeyConstraint(["firm_id"], ["firms.id"], ondelete="RESTRICT", name="fk_extfield_firm"),
        sa.ForeignKeyConstraint(["firm_id", "extraction_run_id"], ["extraction_runs.firm_id", "extraction_runs.id"], ondelete="RESTRICT", name="fk_extfield_run"),
        sa.ForeignKeyConstraint(["firm_id", "document_id"], ["documents.firm_id", "documents.id"], ondelete="RESTRICT", name="fk_extfield_doc"),
        sa.CheckConstraint("validation_status IN ('valid', 'warning', 'failed', 'missing')", name="ck_extracted_fields_validation_status_valid"),
        sa.CheckConstraint("currency IS NULL OR currency ~ '^[A-Z]{3}$'", name="ck_extracted_fields_currency_iso4217"),
    )
    op.create_index("ix_extfield_firm_run", "extracted_fields", ["firm_id", "extraction_run_id"])

    # 5. extraction_corrections (append-only human correction trail)
    op.create_table(
        "extraction_corrections",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("firm_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("extraction_run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("extracted_field_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("field_path", sa.String(length=128), nullable=False),
        sa.Column("original_value_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("corrected_value_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("correction_reason", sa.Text(), nullable=False),
        sa.Column("corrected_by_membership_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("timezone('UTC', now())"), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_extraction_corrections"),
        sa.ForeignKeyConstraint(["firm_id"], ["firms.id"], ondelete="RESTRICT", name="fk_extcorr_firm"),
        sa.ForeignKeyConstraint(["firm_id", "extraction_run_id"], ["extraction_runs.firm_id", "extraction_runs.id"], ondelete="RESTRICT", name="fk_extcorr_run"),
        sa.ForeignKeyConstraint(["firm_id", "extracted_field_id"], ["extracted_fields.firm_id", "extracted_fields.id"], ondelete="RESTRICT", name="fk_extcorr_field"),
        sa.ForeignKeyConstraint(["firm_id", "corrected_by_membership_id"], ["firm_memberships.firm_id", "firm_memberships.id"], ondelete="RESTRICT", name="fk_extcorr_actor"),
    )
    op.create_index("ix_extcorr_firm_run", "extraction_corrections", ["firm_id", "extraction_run_id", "created_at"])

    # 6. ai_analysis_results (strictly advisory exception intelligence & reconciliation suggestions)
    op.create_table(
        "ai_analysis_results",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("firm_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("client_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("period_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("analysis_kind", sa.String(length=40), nullable=False),
        sa.Column("target_entity_type", sa.String(length=64), nullable=False),
        sa.Column("target_entity_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("provider_name", sa.String(length=64), nullable=False),
        sa.Column("model_name", sa.String(length=128), nullable=False),
        sa.Column("prompt_version", sa.String(length=32), nullable=False),
        sa.Column("advisory_only", sa.Boolean(), server_default=sa.text("TRUE"), nullable=False),
        sa.Column("untrusted_input_isolated", sa.Boolean(), server_default=sa.text("TRUE"), nullable=False),
        sa.Column("deterministic_findings", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("ai_hypotheses", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("candidate_matches", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("evidence_refs", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("review_status", sa.String(length=32), server_default=sa.text("'pending_review'"), nullable=False),
        sa.Column("created_by_membership_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("reviewed_by_membership_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("timezone('UTC', now())"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("timezone('UTC', now())"), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_ai_analysis_results"),
        sa.ForeignKeyConstraint(["firm_id"], ["firms.id"], ondelete="RESTRICT", name="fk_aianalysis_firm"),
        sa.ForeignKeyConstraint(["firm_id", "client_id"], ["clients.firm_id", "clients.id"], ondelete="RESTRICT", name="fk_aianalysis_client"),
        sa.ForeignKeyConstraint(["firm_id", "period_id"], ["accounting_periods.firm_id", "accounting_periods.id"], ondelete="RESTRICT", name="fk_aianalysis_period"),
        sa.ForeignKeyConstraint(["firm_id", "created_by_membership_id"], ["firm_memberships.firm_id", "firm_memberships.id"], ondelete="SET NULL", name="fk_aianalysis_creator"),
        sa.ForeignKeyConstraint(["firm_id", "reviewed_by_membership_id"], ["firm_memberships.firm_id", "firm_memberships.id"], ondelete="SET NULL", name="fk_aianalysis_reviewer"),
        sa.CheckConstraint("analysis_kind IN ('exception_intelligence', 'reconciliation_assistance')", name="ck_ai_analysis_results_analysis_kind_valid"),
        sa.CheckConstraint("advisory_only = TRUE", name="ck_ai_analysis_results_advisory_only_required"),
        sa.CheckConstraint("untrusted_input_isolated = TRUE", name="ck_ai_analysis_results_untrusted_input_isolated_required"),
        sa.CheckConstraint("review_status IN ('pending_review', 'acknowledged', 'dismissed')", name="ck_ai_analysis_results_review_status_valid"),
    )
    op.create_index("ix_aianalysis_firm_client_kind", "ai_analysis_results", ["firm_id", "client_id", "analysis_kind", "created_at"])

    # 7. Append-only provenance & snapshot immutability triggers
    op.execute(
        """
        CREATE OR REPLACE FUNCTION cv_p5_immutable_provenance()
        RETURNS TRIGGER AS $$
        BEGIN
            RAISE EXCEPTION 'Provenance table % is append-only and immutable', TG_TABLE_NAME
                USING ERRCODE = '55000';
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    for tbl in _IMMUTABLE_TABLES:
        op.execute(
            f"""
            CREATE TRIGGER trg_{tbl}_immutable
            BEFORE UPDATE OR DELETE ON {tbl}
            FOR EACH ROW EXECUTE FUNCTION cv_p5_immutable_provenance();
            """
        )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION cv_p5_protect_extraction_snapshot()
        RETURNS TRIGGER AS $$
        BEGIN
            IF OLD.extracted_payload IS DISTINCT FROM NEW.extracted_payload THEN
                RAISE EXCEPTION 'Original extracted_payload snapshot on extraction_runs is immutable'
                    USING ERRCODE = '55000';
            END IF;
            IF NEW.status IN ('extracted', 'validation_failed', 'needs_review', 'approved', 'rejected', 'failed')
               AND OLD.status = 'approved'
               AND NEW.status <> 'approved' THEN
                RAISE EXCEPTION 'Approved extraction run % cannot revert to %', OLD.id, NEW.status
                    USING ERRCODE = '55000';
            END IF;
            NEW.version := OLD.version + 1;
            NEW.updated_at := timezone('UTC', now());
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_extraction_runs_protect_snapshot
        BEFORE UPDATE ON extraction_runs
        FOR EACH ROW EXECUTE FUNCTION cv_p5_protect_extraction_snapshot();
        """
    )

    # 8. FORCE ROW LEVEL SECURITY + least-privilege clientvault_app grants
    for tbl in _ALL_P5_TABLES:
        op.execute(f"ALTER TABLE {tbl} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {tbl} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"""
            CREATE POLICY rls_{tbl}_tenant_isolation ON {tbl}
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
                GRANT SELECT, INSERT ON document_ocr_results TO clientvault_app;
                GRANT SELECT, INSERT ON extracted_fields TO clientvault_app;
                GRANT SELECT, INSERT ON extraction_corrections TO clientvault_app;
                GRANT SELECT, INSERT, UPDATE ON extraction_runs TO clientvault_app;
                GRANT SELECT, INSERT, UPDATE ON ai_analysis_results TO clientvault_app;
            END IF;
        END $$;
        """
    )


def downgrade() -> None:
    for tbl in _ALL_P5_TABLES:
        op.execute(f"DROP POLICY IF EXISTS rls_{tbl}_tenant_isolation ON {tbl}")

    op.execute("DROP TRIGGER IF EXISTS trg_extraction_runs_protect_snapshot ON extraction_runs")
    op.execute("DROP FUNCTION IF EXISTS cv_p5_protect_extraction_snapshot()")

    for tbl in _IMMUTABLE_TABLES:
        op.execute(f"DROP TRIGGER IF EXISTS trg_{tbl}_immutable ON {tbl}")
    op.execute("DROP FUNCTION IF EXISTS cv_p5_immutable_provenance()")

    op.drop_index("ix_aianalysis_firm_client_kind", table_name="ai_analysis_results")
    op.drop_table("ai_analysis_results")

    op.drop_index("ix_extcorr_firm_run", table_name="extraction_corrections")
    op.drop_table("extraction_corrections")

    op.drop_index("ix_extfield_firm_run", table_name="extracted_fields")
    op.drop_table("extracted_fields")

    op.drop_index("ix_extrun_firm_doc_status", table_name="extraction_runs")
    op.drop_table("extraction_runs")

    op.drop_index("ix_ocr_firm_doc", table_name="document_ocr_results")
    op.drop_table("document_ocr_results")

    op.drop_constraint("ck_documents_page_count_positive", "documents", type_="check")
    op.drop_constraint("ck_documents_scan_status_valid", "documents", type_="check")
    op.drop_constraint("ck_documents_document_category_valid", "documents", type_="check")
    op.drop_constraint("ck_documents_processing_status_valid", "documents", type_="check")
    op.create_check_constraint(
        "ck_documents_processing_status_valid",
        "documents",
        "processing_status IN ('registered', 'validated', 'archived')",
    )
    op.drop_column("documents", "page_count")
    op.drop_column("documents", "scan_detail")
    op.drop_column("documents", "scan_status")
    op.drop_column("documents", "document_category")
