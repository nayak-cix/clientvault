"""Phase 1 Hybrid RAG knowledge store, accounting policies, and document-level ABAC.

Revision ID: 20261218_0007
Revises: 20261215_0006
Create Date: 2026-12-18 15:15:00+00:00
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "20261218_0007"
down_revision: Union[str, None] = "20261215_0006"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_RAG_TENANT_TABLES = (
    "accounting_policies",
    "client_access_grants",
    "rag_documents",
    "rag_chunks",
    "rag_retrieval_logs",
)


def upgrade() -> None:
    # 1. PostgreSQL native cosine similarity helper over DOUBLE PRECISION[] vectors
    op.execute(
        """
        CREATE OR REPLACE FUNCTION cv_cosine_similarity(a double precision[], b double precision[])
        RETURNS double precision AS $$
        DECLARE
            dot_prod double precision := 0.0;
            norm_a double precision := 0.0;
            norm_b double precision := 0.0;
            len_a integer;
            len_b integer;
            i integer;
        BEGIN
            len_a := COALESCE(array_length(a, 1), 0);
            len_b := COALESCE(array_length(b, 1), 0);
            IF len_a = 0 OR len_a <> len_b THEN
                RETURN 0.0;
            END IF;
            FOR i IN 1..len_a LOOP
                dot_prod := dot_prod + (a[i] * b[i]);
                norm_a := norm_a + (a[i] * a[i]);
                norm_b := norm_b + (b[i] * b[i]);
            END LOOP;
            IF norm_a <= 0.0 OR norm_b <= 0.0 THEN
                RETURN 0.0;
            END IF;
            RETURN dot_prod / (sqrt(norm_a) * sqrt(norm_b));
        END;
        $$ LANGUAGE plpgsql IMMUTABLE STRICT;
        """
    )

    # 2. accounting_policies
    op.create_table(
        "accounting_policies",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("firm_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("client_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("policy_code", sa.String(length=64), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column(
            "category",
            sa.String(length=64),
            server_default=sa.text("'general'"),
            nullable=False,
        ),
        sa.Column("content_text", sa.Text(), nullable=False),
        sa.Column("effective_from", sa.Date(), nullable=True),
        sa.Column("effective_to", sa.Date(), nullable=True),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column(
            "status",
            sa.String(length=32),
            server_default=sa.text("'active'"),
            nullable=False,
        ),
        sa.Column(
            "sensitivity_level",
            sa.String(length=24),
            server_default=sa.text("'standard'"),
            nullable=False,
        ),
        sa.Column(
            "allowed_roles",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "created_by_membership_id", postgresql.UUID(as_uuid=True), nullable=True
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("timezone('UTC', now())"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("timezone('UTC', now())"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_accounting_policies"),
        sa.UniqueConstraint("firm_id", "id", name="uq_accounting_policies_firm_id_id"),
        sa.UniqueConstraint(
            "firm_id",
            "policy_code",
            "version",
            name="uq_accounting_policies_firm_code_version",
        ),
        sa.ForeignKeyConstraint(
            ["firm_id"], ["firms.id"], ondelete="RESTRICT", name="fk_accpol_firm"
        ),
        sa.ForeignKeyConstraint(
            ["firm_id", "client_id"],
            ["clients.firm_id", "clients.id"],
            ondelete="RESTRICT",
            name="fk_accpol_client",
        ),
        sa.ForeignKeyConstraint(
            ["firm_id", "created_by_membership_id"],
            ["firm_memberships.firm_id", "firm_memberships.id"],
            ondelete="SET NULL",
            name="fk_accpol_creator",
        ),
        sa.CheckConstraint(
            "category IN ('revenue_recognition', 'expense_classification', 'reconciliation_threshold', 'close_procedure', 'approval_matrix', 'tax_compliance', 'general')",
            name="ck_accounting_policies_category_valid",
        ),
        sa.CheckConstraint(
            "status IN ('draft', 'active', 'superseded', 'archived')",
            name="ck_accounting_policies_status_valid",
        ),
        sa.CheckConstraint(
            "sensitivity_level IN ('standard', 'restricted', 'confidential')",
            name="ck_accounting_policies_sensitivity_valid",
        ),
        sa.CheckConstraint(
            "version >= 1", name="ck_accounting_policies_version_positive"
        ),
    )
    op.create_index(
        "ix_accpol_firm_status",
        "accounting_policies",
        ["firm_id", "status", "client_id"],
    )

    # 3. client_access_grants (ABAC per-membership client access controls)
    op.create_table(
        "client_access_grants",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("firm_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("membership_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("client_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "access_level",
            sa.String(length=24),
            server_default=sa.text("'read'"),
            nullable=False,
        ),
        sa.Column(
            "granted_by_membership_id", postgresql.UUID(as_uuid=True), nullable=True
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("timezone('UTC', now())"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("timezone('UTC', now())"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_client_access_grants"),
        sa.UniqueConstraint(
            "firm_id",
            "membership_id",
            "client_id",
            name="uq_client_access_grants_firm_member_client",
        ),
        sa.ForeignKeyConstraint(
            ["firm_id"], ["firms.id"], ondelete="RESTRICT", name="fk_cag_firm"
        ),
        sa.ForeignKeyConstraint(
            ["firm_id", "membership_id"],
            ["firm_memberships.firm_id", "firm_memberships.id"],
            ondelete="CASCADE",
            name="fk_cag_membership",
        ),
        sa.ForeignKeyConstraint(
            ["firm_id", "client_id"],
            ["clients.firm_id", "clients.id"],
            ondelete="RESTRICT",
            name="fk_cag_client",
        ),
        sa.ForeignKeyConstraint(
            ["firm_id", "granted_by_membership_id"],
            ["firm_memberships.firm_id", "firm_memberships.id"],
            ondelete="SET NULL",
            name="fk_cag_grantor",
        ),
        sa.CheckConstraint(
            "access_level IN ('read', 'investigate', 'approve')",
            name="ck_client_access_grants_access_level_valid",
        ),
    )
    op.create_index(
        "ix_cag_firm_member",
        "client_access_grants",
        ["firm_id", "membership_id"],
    )

    # 4. rag_documents (source provenance, soft-delete sync, ABAC metadata)
    op.create_table(
        "rag_documents",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("firm_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("client_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("period_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("source_type", sa.String(length=40), nullable=False),
        sa.Column("source_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("normalized_text", sa.Text(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column(
            "sensitivity_level",
            sa.String(length=24),
            server_default=sa.text("'standard'"),
            nullable=False,
        ),
        sa.Column(
            "allowed_roles",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "allowed_membership_ids",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "metadata_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "sync_status",
            sa.String(length=24),
            server_default=sa.text("'indexed'"),
            nullable=False,
        ),
        sa.Column("source_updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("timezone('UTC', now())"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("timezone('UTC', now())"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_rag_documents"),
        sa.UniqueConstraint("firm_id", "id", name="uq_rag_documents_firm_id_id"),
        sa.UniqueConstraint(
            "firm_id", "source_type", "source_id", name="uq_rag_documents_firm_source"
        ),
        sa.ForeignKeyConstraint(
            ["firm_id"], ["firms.id"], ondelete="RESTRICT", name="fk_ragdoc_firm"
        ),
        sa.ForeignKeyConstraint(
            ["firm_id", "client_id"],
            ["clients.firm_id", "clients.id"],
            ondelete="RESTRICT",
            name="fk_ragdoc_client",
        ),
        sa.ForeignKeyConstraint(
            ["firm_id", "period_id"],
            ["accounting_periods.firm_id", "accounting_periods.id"],
            ondelete="RESTRICT",
            name="fk_ragdoc_period",
        ),
        sa.CheckConstraint(
            "source_type IN ('invoice', 'document', 'vendor_customer', 'accounting_policy', 'reconciliation_case', 'exception', 'close_record', 'audit_event')",
            name="ck_rag_documents_source_type_valid",
        ),
        sa.CheckConstraint(
            "sensitivity_level IN ('standard', 'restricted', 'confidential')",
            name="ck_rag_documents_sensitivity_valid",
        ),
        sa.CheckConstraint(
            "sync_status IN ('pending', 'indexed', 'deleted', 'failed')",
            name="ck_rag_documents_sync_status_valid",
        ),
        sa.CheckConstraint(
            "content_hash ~ '^[0-9a-f]{64}$'",
            name="ck_rag_documents_content_hash_sha256",
        ),
    )
    op.create_index(
        "ix_rag_docs_firm_source",
        "rag_documents",
        ["firm_id", "source_type", "sync_status"],
    )
    op.create_index(
        "ix_rag_docs_firm_client",
        "rag_documents",
        ["firm_id", "client_id", "sync_status"],
    )

    # 5. rag_chunks (GIN TSVECTOR + DOUBLE PRECISION[] embeddings)
    op.create_table(
        "rag_chunks",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("firm_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("rag_document_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("client_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("period_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("source_type", sa.String(length=40), nullable=False),
        sa.Column("source_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("chunk_index", sa.Integer(), nullable=False),
        sa.Column("content_text", sa.Text(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("token_count", sa.Integer(), nullable=False),
        sa.Column(
            "metadata_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("search_tsv", postgresql.TSVECTOR(), nullable=False),
        sa.Column("embedding_provider", sa.String(length=64), nullable=False),
        sa.Column("embedding_model", sa.String(length=128), nullable=False),
        sa.Column("embedding_dim", sa.Integer(), nullable=False),
        sa.Column(
            "embedding_vector",
            postgresql.ARRAY(sa.Double()),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("timezone('UTC', now())"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_rag_chunks"),
        sa.UniqueConstraint(
            "firm_id",
            "rag_document_id",
            "chunk_index",
            name="uq_rag_chunks_firm_doc_chunk",
        ),
        sa.ForeignKeyConstraint(
            ["firm_id"], ["firms.id"], ondelete="RESTRICT", name="fk_ragchunk_firm"
        ),
        sa.ForeignKeyConstraint(
            ["firm_id", "rag_document_id"],
            ["rag_documents.firm_id", "rag_documents.id"],
            ondelete="CASCADE",
            name="fk_ragchunk_doc",
        ),
        sa.CheckConstraint(
            "chunk_index >= 0", name="ck_rag_chunks_chunk_index_non_negative"
        ),
        sa.CheckConstraint(
            "token_count >= 0", name="ck_rag_chunks_token_count_non_negative"
        ),
        sa.CheckConstraint(
            "embedding_dim >= 1", name="ck_rag_chunks_embedding_dim_positive"
        ),
        sa.CheckConstraint(
            "content_hash ~ '^[0-9a-f]{64}$'",
            name="ck_rag_chunks_content_hash_sha256",
        ),
    )
    op.create_index(
        "ix_rag_chunks_search_tsv",
        "rag_chunks",
        ["search_tsv"],
        postgresql_using="gin",
    )
    op.create_index(
        "ix_rag_chunks_firm_source",
        "rag_chunks",
        ["firm_id", "source_type", "client_id", "embedding_dim"],
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION cv_rag_chunks_sync_tsv()
        RETURNS TRIGGER AS $$
        BEGIN
            NEW.search_tsv := to_tsvector('english', COALESCE(NEW.content_text, ''));
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_rag_chunks_sync_tsv
        BEFORE INSERT OR UPDATE OF content_text ON rag_chunks
        FOR EACH ROW EXECUTE FUNCTION cv_rag_chunks_sync_tsv();
        """
    )

    # 6. rag_retrieval_logs (append-only retrieval audit trace)
    op.create_table(
        "rag_retrieval_logs",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("firm_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "actor_membership_id", postgresql.UUID(as_uuid=True), nullable=True
        ),
        sa.Column("query_hash", sa.String(length=64), nullable=False),
        sa.Column(
            "source_types",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("client_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("top_k", sa.Integer(), nullable=False),
        sa.Column("retrieved_count", sa.Integer(), nullable=False),
        sa.Column("top_score", sa.Numeric(precision=6, scale=4), nullable=True),
        sa.Column(
            "confidence_passed",
            sa.Boolean(),
            server_default=sa.text("FALSE"),
            nullable=False,
        ),
        sa.Column(
            "retrieved_chunk_ids",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "latency_ms", sa.Integer(), server_default=sa.text("0"), nullable=False
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("timezone('UTC', now())"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_rag_retrieval_logs"),
        sa.ForeignKeyConstraint(
            ["firm_id"], ["firms.id"], ondelete="RESTRICT", name="fk_raglog_firm"
        ),
        sa.ForeignKeyConstraint(
            ["firm_id", "actor_membership_id"],
            ["firm_memberships.firm_id", "firm_memberships.id"],
            ondelete="SET NULL",
            name="fk_raglog_actor",
        ),
        sa.CheckConstraint(
            "query_hash ~ '^[0-9a-f]{64}$'",
            name="ck_rag_retrieval_logs_query_hash_sha256",
        ),
        sa.CheckConstraint("top_k >= 1", name="ck_rag_retrieval_logs_top_k_positive"),
        sa.CheckConstraint(
            "retrieved_count >= 0",
            name="ck_rag_retrieval_logs_retrieved_count_non_negative",
        ),
        sa.CheckConstraint(
            "latency_ms >= 0", name="ck_rag_retrieval_logs_latency_ms_non_negative"
        ),
    )
    op.create_index(
        "ix_rag_logs_firm_created",
        "rag_retrieval_logs",
        ["firm_id", "created_at"],
    )
    op.execute(
        """
        CREATE TRIGGER trg_rag_retrieval_logs_immutable
        BEFORE UPDATE OR DELETE ON rag_retrieval_logs
        FOR EACH ROW EXECUTE FUNCTION cv_p5_immutable_provenance();
        """
    )

    # 7. ENABLE + FORCE ROW LEVEL SECURITY & least-privilege grants
    for tbl in _RAG_TENANT_TABLES:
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
                GRANT SELECT, INSERT, UPDATE ON accounting_policies TO clientvault_app;
                GRANT SELECT, INSERT, UPDATE, DELETE ON client_access_grants TO clientvault_app;
                GRANT SELECT, INSERT, UPDATE ON rag_documents TO clientvault_app;
                GRANT SELECT, INSERT, DELETE ON rag_chunks TO clientvault_app;
                GRANT SELECT, INSERT ON rag_retrieval_logs TO clientvault_app;
            END IF;
        END $$;
        """
    )


def downgrade() -> None:
    for tbl in _RAG_TENANT_TABLES:
        op.execute(f"DROP POLICY IF EXISTS rls_{tbl}_tenant_isolation ON {tbl}")

    op.execute(
        "DROP TRIGGER IF EXISTS trg_rag_retrieval_logs_immutable ON rag_retrieval_logs"
    )
    op.drop_index("ix_rag_logs_firm_created", table_name="rag_retrieval_logs")
    op.drop_table("rag_retrieval_logs")

    op.execute("DROP TRIGGER IF EXISTS trg_rag_chunks_sync_tsv ON rag_chunks")
    op.execute("DROP FUNCTION IF EXISTS cv_rag_chunks_sync_tsv()")
    op.drop_index("ix_rag_chunks_firm_source", table_name="rag_chunks")
    op.drop_index("ix_rag_chunks_search_tsv", table_name="rag_chunks")
    op.drop_table("rag_chunks")

    op.drop_index("ix_rag_docs_firm_client", table_name="rag_documents")
    op.drop_index("ix_rag_docs_firm_source", table_name="rag_documents")
    op.drop_table("rag_documents")

    op.drop_index("ix_cag_firm_member", table_name="client_access_grants")
    op.drop_table("client_access_grants")

    op.drop_index("ix_accpol_firm_status", table_name="accounting_policies")
    op.drop_table("accounting_policies")

    op.execute("DROP FUNCTION IF EXISTS cv_cosine_similarity(double precision[], double precision[])")
