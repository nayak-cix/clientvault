"""Phase 3 Agentic Workflows & Orchestration tables: agent_workflow_runs and immutable agent_workflow_steps.

Revision ID: 20261218_0009
Revises: 20261218_0008
Create Date: 2026-12-18 19:30:00+00:00
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "20261218_0009"
down_revision: Union[str, None] = "20261218_0008"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_AGENT_TABLES = ("agent_workflow_runs", "agent_workflow_steps")


def upgrade() -> None:
    op.create_table(
        "agent_workflow_runs",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("firm_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("client_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("period_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("exception_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("document_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "reconciliation_run_id", postgresql.UUID(as_uuid=True), nullable=True
        ),
        sa.Column("workflow_type", sa.String(length=48), nullable=False),
        sa.Column(
            "current_state",
            sa.String(length=40),
            server_default=sa.text("'queued'"),
            nullable=False,
        ),
        sa.Column("idempotency_key", sa.String(length=160), nullable=False),
        sa.Column("request_hash", sa.String(length=64), nullable=False),
        sa.Column(
            "initiated_by_membership_id", postgresql.UUID(as_uuid=True), nullable=False
        ),
        sa.Column("background_job_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "pending_approval_request_id", postgresql.UUID(as_uuid=True), nullable=True
        ),
        sa.Column(
            "input_parameters",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "checkpoint_data",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "evidence_bundle",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "final_report", postgresql.JSONB(astext_type=sa.Text()), nullable=True
        ),
        sa.Column(
            "requires_human_approval",
            sa.Boolean(),
            server_default=sa.text("FALSE"),
            nullable=False,
        ),
        sa.Column(
            "attempt_count", sa.Integer(), server_default=sa.text("0"), nullable=False
        ),
        sa.Column(
            "max_attempts", sa.Integer(), server_default=sa.text("3"), nullable=False
        ),
        sa.Column(
            "step_timeout_seconds",
            sa.Integer(),
            server_default=sa.text("30"),
            nullable=False,
        ),
        sa.Column("failure_code", sa.String(length=64), nullable=True),
        sa.Column("failure_reason", sa.Text(), nullable=True),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("paused_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.PrimaryKeyConstraint("id", name="pk_agent_workflow_runs"),
        sa.UniqueConstraint("firm_id", "id", name="uq_agent_workflow_runs_firm_id_id"),
        sa.UniqueConstraint(
            "firm_id",
            "workflow_type",
            "idempotency_key",
            name="uq_agent_workflow_runs_firm_type_idem",
        ),
        sa.ForeignKeyConstraint(
            ["firm_id"], ["firms.id"], ondelete="RESTRICT", name="fk_agwf_firm"
        ),
        sa.ForeignKeyConstraint(
            ["firm_id", "client_id"],
            ["clients.firm_id", "clients.id"],
            ondelete="RESTRICT",
            name="fk_agwf_client",
        ),
        sa.ForeignKeyConstraint(
            ["firm_id", "period_id"],
            ["accounting_periods.firm_id", "accounting_periods.id"],
            ondelete="RESTRICT",
            name="fk_agwf_period",
        ),
        sa.ForeignKeyConstraint(
            ["firm_id", "exception_id"],
            ["exceptions.firm_id", "exceptions.id"],
            ondelete="RESTRICT",
            name="fk_agwf_exception",
        ),
        sa.ForeignKeyConstraint(
            ["firm_id", "document_id"],
            ["documents.firm_id", "documents.id"],
            ondelete="RESTRICT",
            name="fk_agwf_document",
        ),
        sa.ForeignKeyConstraint(
            ["firm_id", "reconciliation_run_id"],
            ["reconciliation_runs.firm_id", "reconciliation_runs.id"],
            ondelete="RESTRICT",
            name="fk_agwf_recon_run",
        ),
        sa.ForeignKeyConstraint(
            ["firm_id", "initiated_by_membership_id"],
            ["firm_memberships.firm_id", "firm_memberships.id"],
            ondelete="RESTRICT",
            name="fk_agwf_initiator",
        ),
        sa.ForeignKeyConstraint(
            ["background_job_id"],
            ["background_jobs.id"],
            ondelete="SET NULL",
            name="fk_agwf_job",
        ),
        sa.ForeignKeyConstraint(
            ["firm_id", "pending_approval_request_id"],
            ["tool_approval_requests.firm_id", "tool_approval_requests.id"],
            ondelete="SET NULL",
            name="fk_agwf_pending_approval",
        ),
        sa.CheckConstraint(
            "workflow_type IN ('financial_investigation', 'reconciliation_investigation', 'document_intelligence', 'close_coordination')",
            name="ck_agent_workflow_runs_workflow_type_valid",
        ),
        sa.CheckConstraint(
            "current_state IN ('queued', 'gathering_evidence', 'retrieving_knowledge', 'analyzing', 'recommending', 'awaiting_approval', 'executing_approved_action', 'paused', 'completed', 'failed', 'cancelled')",
            name="ck_agent_workflow_runs_current_state_valid",
        ),
        sa.CheckConstraint(
            "request_hash ~ '^[0-9a-f]{64}$'",
            name="ck_agent_workflow_runs_request_hash_sha256",
        ),
        sa.CheckConstraint(
            "attempt_count >= 0", name="ck_agent_workflow_runs_attempt_non_negative"
        ),
        sa.CheckConstraint(
            "max_attempts >= 1", name="ck_agent_workflow_runs_max_attempts_positive"
        ),
        sa.CheckConstraint(
            "step_timeout_seconds >= 1",
            name="ck_agent_workflow_runs_timeout_positive",
        ),
        sa.CheckConstraint(
            "version >= 1", name="ck_agent_workflow_runs_version_positive"
        ),
    )
    op.create_index(
        "ix_agwf_firm_state",
        "agent_workflow_runs",
        ["firm_id", "current_state", "created_at"],
    )
    op.create_index(
        "ix_agwf_firm_client",
        "agent_workflow_runs",
        ["firm_id", "client_id", "workflow_type"],
    )

    op.create_table(
        "agent_workflow_steps",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("firm_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("workflow_run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("step_order", sa.Integer(), nullable=False),
        sa.Column("agent_name", sa.String(length=64), nullable=False),
        sa.Column("from_state", sa.String(length=40), nullable=False),
        sa.Column("to_state", sa.String(length=40), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column(
            "tool_execution_ids",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("model_provider", sa.String(length=64), nullable=True),
        sa.Column("model_name", sa.String(length=128), nullable=True),
        sa.Column("prompt_version", sa.String(length=32), nullable=True),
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
        sa.Column(
            "citations",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "token_usage",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "latency_ms", sa.Integer(), server_default=sa.text("0"), nullable=False
        ),
        sa.Column(
            "attempt_number", sa.Integer(), server_default=sa.text("1"), nullable=False
        ),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("error_detail", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("timezone('UTC', now())"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_agent_workflow_steps"),
        sa.UniqueConstraint(
            "firm_id",
            "workflow_run_id",
            "step_order",
            name="uq_agent_workflow_steps_firm_run_order",
        ),
        sa.ForeignKeyConstraint(
            ["firm_id"], ["firms.id"], ondelete="RESTRICT", name="fk_agstep_firm"
        ),
        sa.ForeignKeyConstraint(
            ["firm_id", "workflow_run_id"],
            ["agent_workflow_runs.firm_id", "agent_workflow_runs.id"],
            ondelete="CASCADE",
            name="fk_agstep_run",
        ),
        sa.CheckConstraint(
            "step_order >= 1", name="ck_agent_workflow_steps_step_order_positive"
        ),
        sa.CheckConstraint(
            "status IN ('succeeded', 'waiting_approval', 'paused', 'failed', 'skipped')",
            name="ck_agent_workflow_steps_status_valid",
        ),
        sa.CheckConstraint(
            "latency_ms >= 0", name="ck_agent_workflow_steps_latency_non_negative"
        ),
        sa.CheckConstraint(
            "attempt_number >= 1", name="ck_agent_workflow_steps_attempt_positive"
        ),
    )
    op.create_index(
        "ix_agstep_firm_run",
        "agent_workflow_steps",
        ["firm_id", "workflow_run_id", "step_order"],
    )

    op.execute(
        """
        CREATE TRIGGER trg_agent_workflow_steps_immutable
        BEFORE UPDATE OR DELETE ON agent_workflow_steps
        FOR EACH ROW EXECUTE FUNCTION cv_p5_immutable_provenance();
        """
    )

    for tbl in _AGENT_TABLES:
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
                GRANT SELECT, INSERT, UPDATE ON agent_workflow_runs TO clientvault_app;
                GRANT SELECT, INSERT ON agent_workflow_steps TO clientvault_app;
            END IF;
        END $$;
        """
    )


def downgrade() -> None:
    for tbl in _AGENT_TABLES:
        op.execute(f"DROP POLICY IF EXISTS rls_{tbl}_tenant_isolation ON {tbl}")

    op.execute(
        "DROP TRIGGER IF EXISTS trg_agent_workflow_steps_immutable ON agent_workflow_steps"
    )
    op.drop_index("ix_agstep_firm_run", table_name="agent_workflow_steps")
    op.drop_table("agent_workflow_steps")

    op.drop_index("ix_agwf_firm_client", table_name="agent_workflow_runs")
    op.drop_index("ix_agwf_firm_state", table_name="agent_workflow_runs")
    op.drop_table("agent_workflow_runs")
