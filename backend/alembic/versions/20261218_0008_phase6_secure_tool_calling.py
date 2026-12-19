"""Phase 2 Secure Tool Calling tables: tool_approval_requests and immutable tool_executions.

Revision ID: 20261218_0008
Revises: 20261218_0007
Create Date: 2026-12-18 19:00:00+00:00
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "20261218_0008"
down_revision: Union[str, None] = "20261218_0007"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TOOL_TABLES = ("tool_approval_requests", "tool_executions")


def upgrade() -> None:
    op.create_table(
        "tool_approval_requests",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("firm_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("client_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "requested_by_membership_id", postgresql.UUID(as_uuid=True), nullable=False
        ),
        sa.Column("tool_name", sa.String(length=80), nullable=False),
        sa.Column("tool_version", sa.String(length=32), nullable=False),
        sa.Column(
            "action_payload",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("request_hash", sa.String(length=64), nullable=False),
        sa.Column("rationale", sa.Text(), nullable=False),
        sa.Column(
            "evidence_refs",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.String(length=24),
            server_default=sa.text("'pending'"),
            nullable=False,
        ),
        sa.Column(
            "decided_by_membership_id", postgresql.UUID(as_uuid=True), nullable=True
        ),
        sa.Column("decision_notes", sa.Text(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("executed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "executed_tool_execution_id", postgresql.UUID(as_uuid=True), nullable=True
        ),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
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
        sa.PrimaryKeyConstraint("id", name="pk_tool_approval_requests"),
        sa.UniqueConstraint("firm_id", "id", name="uq_tool_approval_requests_firm_id_id"),
        sa.ForeignKeyConstraint(
            ["firm_id"], ["firms.id"], ondelete="RESTRICT", name="fk_toolappr_firm"
        ),
        sa.ForeignKeyConstraint(
            ["firm_id", "client_id"],
            ["clients.firm_id", "clients.id"],
            ondelete="RESTRICT",
            name="fk_toolappr_client",
        ),
        sa.ForeignKeyConstraint(
            ["firm_id", "requested_by_membership_id"],
            ["firm_memberships.firm_id", "firm_memberships.id"],
            ondelete="RESTRICT",
            name="fk_toolappr_requester",
        ),
        sa.ForeignKeyConstraint(
            ["firm_id", "decided_by_membership_id"],
            ["firm_memberships.firm_id", "firm_memberships.id"],
            ondelete="SET NULL",
            name="fk_toolappr_decider",
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'approved', 'rejected', 'executed', 'expired')",
            name="ck_tool_approval_requests_status_valid",
        ),
        sa.CheckConstraint(
            "request_hash ~ '^[0-9a-f]{64}$'",
            name="ck_tool_approval_requests_request_hash_sha256",
        ),
        sa.CheckConstraint(
            "decided_by_membership_id IS NULL OR decided_by_membership_id <> requested_by_membership_id",
            name="ck_tool_approval_requests_separation_of_duties",
        ),
        sa.CheckConstraint(
            "version >= 1", name="ck_tool_approval_requests_version_positive"
        ),
    )
    op.create_index(
        "ix_toolappr_firm_status",
        "tool_approval_requests",
        ["firm_id", "status", "created_at"],
    )

    op.create_table(
        "tool_executions",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("firm_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("client_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("actor_membership_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("actor_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("tool_name", sa.String(length=80), nullable=False),
        sa.Column("tool_version", sa.String(length=32), nullable=False),
        sa.Column("access_mode", sa.String(length=24), nullable=False),
        sa.Column("idempotency_key", sa.String(length=160), nullable=True),
        sa.Column("request_hash", sa.String(length=64), nullable=False),
        sa.Column("approval_request_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "proposal_source",
            sa.String(length=32),
            server_default=sa.text("'api'"),
            nullable=False,
        ),
        sa.Column(
            "input_summary",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "output_summary",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("error_detail", sa.Text(), nullable=True),
        sa.Column(
            "latency_ms", sa.Integer(), server_default=sa.text("0"), nullable=False
        ),
        sa.Column(
            "attempt_count", sa.Integer(), server_default=sa.text("1"), nullable=False
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("timezone('UTC', now())"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_tool_executions"),
        sa.ForeignKeyConstraint(
            ["firm_id"], ["firms.id"], ondelete="RESTRICT", name="fk_toolexec_firm"
        ),
        sa.ForeignKeyConstraint(
            ["firm_id", "actor_membership_id"],
            ["firm_memberships.firm_id", "firm_memberships.id"],
            ondelete="SET NULL",
            name="fk_toolexec_actor_member",
        ),
        sa.ForeignKeyConstraint(
            ["actor_user_id"],
            ["users.id"],
            ondelete="RESTRICT",
            name="fk_toolexec_actor_user",
        ),
        sa.ForeignKeyConstraint(
            ["firm_id", "approval_request_id"],
            ["tool_approval_requests.firm_id", "tool_approval_requests.id"],
            ondelete="RESTRICT",
            name="fk_toolexec_approval",
        ),
        sa.CheckConstraint(
            "access_mode IN ('read_only', 'state_changing')",
            name="ck_tool_executions_access_mode_valid",
        ),
        sa.CheckConstraint(
            "proposal_source IN ('api', 'llm_proposal', 'agent_workflow', 'approval_execution')",
            name="ck_tool_executions_proposal_source_valid",
        ),
        sa.CheckConstraint(
            "status IN ('succeeded', 'rejected_auth', 'rejected_validation', 'failed', 'timed_out', 'pending_approval')",
            name="ck_tool_executions_status_valid",
        ),
        sa.CheckConstraint(
            "request_hash ~ '^[0-9a-f]{64}$'",
            name="ck_tool_executions_request_hash_sha256",
        ),
        sa.CheckConstraint(
            "latency_ms >= 0", name="ck_tool_executions_latency_non_negative"
        ),
        sa.CheckConstraint(
            "attempt_count >= 1", name="ck_tool_executions_attempt_positive"
        ),
    )
    op.create_index(
        "uq_tool_executions_firm_idem",
        "tool_executions",
        ["firm_id", "tool_name", "idempotency_key"],
        unique=True,
        postgresql_where=sa.text(
            "idempotency_key IS NOT NULL AND status IN ('succeeded', 'pending_approval')"
        ),
    )
    op.create_index(
        "ix_toolexec_firm_tool_created",
        "tool_executions",
        ["firm_id", "tool_name", "created_at"],
    )

    op.execute(
        """
        CREATE TRIGGER trg_tool_executions_immutable
        BEFORE UPDATE OR DELETE ON tool_executions
        FOR EACH ROW EXECUTE FUNCTION cv_p5_immutable_provenance();
        """
    )

    for tbl in _TOOL_TABLES:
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
                GRANT SELECT, INSERT, UPDATE ON tool_approval_requests TO clientvault_app;
                GRANT SELECT, INSERT ON tool_executions TO clientvault_app;
            END IF;
        END $$;
        """
    )


def downgrade() -> None:
    for tbl in _TOOL_TABLES:
        op.execute(f"DROP POLICY IF EXISTS rls_{tbl}_tenant_isolation ON {tbl}")

    op.execute("DROP TRIGGER IF EXISTS trg_tool_executions_immutable ON tool_executions")
    op.drop_index("ix_toolexec_firm_tool_created", table_name="tool_executions")
    op.drop_index("uq_tool_executions_firm_idem", table_name="tool_executions")
    op.drop_table("tool_executions")

    op.drop_index("ix_toolappr_firm_status", table_name="tool_approval_requests")
    op.drop_table("tool_approval_requests")
