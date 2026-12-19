"""Phase 4 LLM Evaluation & Observability: traces, versioned datasets, cases, runs, and results.

Revision ID: 20261218_0010
Revises: 20261218_0009
Create Date: 2026-12-18 04:00:00+00:00
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20261218_0010"
down_revision = "20261218_0009"
branch_labels = None
depends_on = None

_TENANT_POLICY_EXPR = "firm_id = NULLIF(current_setting('app.current_firm_id', true), '')::uuid"


def _apply_tenant_rls(table_name: str, *, grant_update: bool) -> None:
    op.execute(f"ALTER TABLE {table_name} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {table_name} FORCE ROW LEVEL SECURITY")
    op.execute(
        f"""
        CREATE POLICY {table_name}_tenant_isolation ON {table_name}
        FOR ALL
        TO clientvault_app
        USING ({_TENANT_POLICY_EXPR})
        WITH CHECK ({_TENANT_POLICY_EXPR})
        """
    )
    privileges = "SELECT, INSERT, UPDATE" if grant_update else "SELECT, INSERT"
    op.execute(f"GRANT {privileges} ON {table_name} TO clientvault_app")


def _drop_tenant_rls(table_name: str) -> None:
    op.execute(f"REVOKE ALL ON {table_name} FROM clientvault_app")
    op.execute(f"DROP POLICY IF EXISTS {table_name}_tenant_isolation ON {table_name}")


def upgrade() -> None:
    op.create_table(
        "ai_execution_traces",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("firm_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("actor_membership_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("correlation_id", sa.String(length=128), nullable=True),
        sa.Column("request_id", sa.String(length=128), nullable=True),
        sa.Column("workflow_run_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("workflow_step_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("tool_execution_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("rag_retrieval_log_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("operation_type", sa.String(length=32), nullable=False),
        sa.Column("provider_name", sa.String(length=64), nullable=False),
        sa.Column("model_name", sa.String(length=128), nullable=False),
        sa.Column(
            "model_version", sa.String(length=128), server_default="v1", nullable=False
        ),
        sa.Column(
            "prompt_version",
            sa.String(length=64),
            server_default="unversioned",
            nullable=False,
        ),
        sa.Column("tool_version", sa.String(length=64), nullable=True),
        sa.Column("prompt_tokens", sa.Integer(), server_default="0", nullable=False),
        sa.Column("completion_tokens", sa.Integer(), server_default="0", nullable=False),
        sa.Column("total_tokens", sa.Integer(), server_default="0", nullable=False),
        sa.Column(
            "estimated_cost_usd",
            sa.Numeric(precision=12, scale=6),
            server_default="0.000000",
            nullable=False,
        ),
        sa.Column("latency_ms", sa.Integer(), server_default="0", nullable=False),
        sa.Column("retry_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("error_category", sa.String(length=64), nullable=True),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column(
            "rag_metadata",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "sanitized_metadata",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_ai_execution_traces"),
        sa.UniqueConstraint("firm_id", "id", name="uq_aitrace_firm_id"),
        sa.ForeignKeyConstraint(
            ["firm_id"], ["firms.id"], ondelete="RESTRICT", name="fk_aitrace_firm"
        ),
        sa.ForeignKeyConstraint(
            ["firm_id", "workflow_run_id"],
            ["agent_workflow_runs.firm_id", "agent_workflow_runs.id"],
            ondelete="RESTRICT",
            name="fk_aitrace_workflow_run",
        ),
        sa.ForeignKeyConstraint(
            ["firm_id", "actor_membership_id"],
            ["firm_memberships.firm_id", "firm_memberships.id"],
            ondelete="RESTRICT",
            name="fk_aitrace_actor_member",
        ),
        sa.CheckConstraint(
            "operation_type IN ('extraction', 'rag_retrieval', 'tool_execution', 'agent_step', 'agent_workflow', 'analysis', 'evaluation')",
            name="ck_ai_execution_traces_operation_type_valid",
        ),
        sa.CheckConstraint(
            "status IN ('succeeded', 'failed', 'rejected', 'timed_out', 'pending_approval', 'fallback')",
            name="ck_ai_execution_traces_status_valid",
        ),
        sa.CheckConstraint(
            "prompt_tokens >= 0",
            name="ck_ai_execution_traces_prompt_tokens_non_negative",
        ),
        sa.CheckConstraint(
            "completion_tokens >= 0",
            name="ck_ai_execution_traces_completion_tokens_non_negative",
        ),
        sa.CheckConstraint(
            "total_tokens >= 0",
            name="ck_ai_execution_traces_total_tokens_non_negative",
        ),
        sa.CheckConstraint(
            "estimated_cost_usd >= 0",
            name="ck_ai_execution_traces_cost_non_negative",
        ),
        sa.CheckConstraint(
            "latency_ms >= 0",
            name="ck_ai_execution_traces_latency_non_negative",
        ),
        sa.CheckConstraint(
            "retry_count >= 0",
            name="ck_ai_execution_traces_retry_count_non_negative",
        ),
    )
    op.create_index(
        "ix_aitraces_firm_created", "ai_execution_traces", ["firm_id", "created_at"]
    )
    op.create_index(
        "ix_aitraces_firm_correlation",
        "ai_execution_traces",
        ["firm_id", "correlation_id"],
    )
    op.create_index(
        "ix_aitraces_firm_workflow",
        "ai_execution_traces",
        ["firm_id", "workflow_run_id", "created_at"],
    )
    op.create_index(
        "ix_aitraces_firm_op_status",
        "ai_execution_traces",
        ["firm_id", "operation_type", "status", "created_at"],
    )

    op.create_table(
        "ai_evaluation_datasets",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("firm_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("dataset_key", sa.String(length=128), nullable=False),
        sa.Column("version", sa.Integer(), server_default="1", nullable=False),
        sa.Column("dimension", sa.String(length=32), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=16), server_default="active", nullable=False),
        sa.Column(
            "metadata_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("created_by_membership_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_ai_evaluation_datasets"),
        sa.UniqueConstraint("firm_id", "id", name="uq_evds_firm_id"),
        sa.UniqueConstraint(
            "firm_id", "dataset_key", "version", name="uq_evds_firm_key_version"
        ),
        sa.ForeignKeyConstraint(
            ["firm_id"], ["firms.id"], ondelete="RESTRICT", name="fk_evds_firm"
        ),
        sa.ForeignKeyConstraint(
            ["firm_id", "created_by_membership_id"],
            ["firm_memberships.firm_id", "firm_memberships.id"],
            ondelete="RESTRICT",
            name="fk_evds_creator",
        ),
        sa.CheckConstraint(
            "dimension IN ('extraction', 'rag', 'tool_calling', 'agent')",
            name="ck_ai_evaluation_datasets_dimension_valid",
        ),
        sa.CheckConstraint(
            "status IN ('active', 'archived')",
            name="ck_ai_evaluation_datasets_status_valid",
        ),
        sa.CheckConstraint(
            "version >= 1", name="ck_ai_evaluation_datasets_version_positive"
        ),
    )
    op.create_index(
        "ix_evds_firm_dimension",
        "ai_evaluation_datasets",
        ["firm_id", "dimension", "status"],
    )

    op.create_table(
        "ai_evaluation_cases",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("firm_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("dataset_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("case_key", sa.String(length=128), nullable=False),
        sa.Column("dimension", sa.String(length=32), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column(
            "input_payload",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "expected_output",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "grading_mode",
            sa.String(length=24),
            server_default="deterministic",
            nullable=False,
        ),
        sa.Column(
            "tags",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_ai_evaluation_cases"),
        sa.UniqueConstraint("firm_id", "id", name="uq_evcase_firm_id"),
        sa.UniqueConstraint(
            "firm_id", "dataset_id", "case_key", name="uq_evcase_firm_ds_key"
        ),
        sa.ForeignKeyConstraint(
            ["firm_id"], ["firms.id"], ondelete="RESTRICT", name="fk_evcase_firm"
        ),
        sa.ForeignKeyConstraint(
            ["firm_id", "dataset_id"],
            ["ai_evaluation_datasets.firm_id", "ai_evaluation_datasets.id"],
            ondelete="CASCADE",
            name="fk_evcase_dataset",
        ),
        sa.CheckConstraint(
            "dimension IN ('extraction', 'rag', 'tool_calling', 'agent')",
            name="ck_ai_evaluation_cases_dimension_valid",
        ),
        sa.CheckConstraint(
            "grading_mode IN ('deterministic', 'hybrid')",
            name="ck_ai_evaluation_cases_grading_mode_valid",
        ),
    )
    op.create_index(
        "ix_evcases_firm_dataset",
        "ai_evaluation_cases",
        ["firm_id", "dataset_id", "created_at"],
    )

    op.create_table(
        "ai_evaluation_runs",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("firm_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("dataset_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("dataset_version", sa.Integer(), nullable=False),
        sa.Column("dimension", sa.String(length=32), nullable=False),
        sa.Column("baseline_run_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("provider_name", sa.String(length=64), nullable=False),
        sa.Column("model_name", sa.String(length=128), nullable=False),
        sa.Column(
            "model_version", sa.String(length=128), server_default="v1", nullable=False
        ),
        sa.Column("prompt_version", sa.String(length=64), nullable=False),
        sa.Column("tool_version", sa.String(length=64), nullable=True),
        sa.Column("evaluator_version", sa.String(length=64), nullable=False),
        sa.Column(
            "methodology",
            sa.String(length=64),
            server_default="deterministic",
            nullable=False,
        ),
        sa.Column(
            "reproducible_config",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("status", sa.String(length=16), server_default="running", nullable=False),
        sa.Column("total_cases", sa.Integer(), server_default="0", nullable=False),
        sa.Column("passed_cases", sa.Integer(), server_default="0", nullable=False),
        sa.Column("failed_cases", sa.Integer(), server_default="0", nullable=False),
        sa.Column(
            "summary_metrics",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "regression_detected",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column(
            "regression_summary",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("total_tokens", sa.Integer(), server_default="0", nullable=False),
        sa.Column(
            "estimated_cost_usd",
            sa.Numeric(precision=12, scale=6),
            server_default="0.000000",
            nullable=False,
        ),
        sa.Column("total_latency_ms", sa.Integer(), server_default="0", nullable=False),
        sa.Column("initiated_by_membership_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_ai_evaluation_runs"),
        sa.UniqueConstraint("firm_id", "id", name="uq_evrun_firm_id"),
        sa.ForeignKeyConstraint(
            ["firm_id"], ["firms.id"], ondelete="RESTRICT", name="fk_evrun_firm"
        ),
        sa.ForeignKeyConstraint(
            ["firm_id", "dataset_id"],
            ["ai_evaluation_datasets.firm_id", "ai_evaluation_datasets.id"],
            ondelete="RESTRICT",
            name="fk_evrun_dataset",
        ),
        sa.ForeignKeyConstraint(
            ["firm_id", "baseline_run_id"],
            ["ai_evaluation_runs.firm_id", "ai_evaluation_runs.id"],
            ondelete="RESTRICT",
            name="fk_evrun_baseline",
        ),
        sa.ForeignKeyConstraint(
            ["firm_id", "initiated_by_membership_id"],
            ["firm_memberships.firm_id", "firm_memberships.id"],
            ondelete="RESTRICT",
            name="fk_evrun_initiator",
        ),
        sa.CheckConstraint(
            "dimension IN ('extraction', 'rag', 'tool_calling', 'agent')",
            name="ck_ai_evaluation_runs_dimension_valid",
        ),
        sa.CheckConstraint(
            "status IN ('running', 'completed', 'failed')",
            name="ck_ai_evaluation_runs_status_valid",
        ),
        sa.CheckConstraint(
            "total_cases >= 0", name="ck_ai_evaluation_runs_total_cases_non_negative"
        ),
        sa.CheckConstraint(
            "passed_cases >= 0", name="ck_ai_evaluation_runs_passed_cases_non_negative"
        ),
        sa.CheckConstraint(
            "failed_cases >= 0", name="ck_ai_evaluation_runs_failed_cases_non_negative"
        ),
        sa.CheckConstraint(
            "total_tokens >= 0", name="ck_ai_evaluation_runs_total_tokens_non_negative"
        ),
        sa.CheckConstraint(
            "estimated_cost_usd >= 0", name="ck_ai_evaluation_runs_cost_non_negative"
        ),
        sa.CheckConstraint(
            "total_latency_ms >= 0", name="ck_ai_evaluation_runs_latency_non_negative"
        ),
    )
    op.create_index(
        "ix_evruns_firm_dim_created",
        "ai_evaluation_runs",
        ["firm_id", "dimension", "created_at"],
    )
    op.create_index(
        "ix_evruns_firm_dataset",
        "ai_evaluation_runs",
        ["firm_id", "dataset_id", "created_at"],
    )

    op.create_table(
        "ai_evaluation_case_results",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("firm_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("evaluation_run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("case_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("case_key", sa.String(length=128), nullable=False),
        sa.Column("dimension", sa.String(length=32), nullable=False),
        sa.Column("passed", sa.Boolean(), nullable=False),
        sa.Column(
            "score",
            sa.Numeric(precision=6, scale=4),
            server_default="0.0000",
            nullable=False,
        ),
        sa.Column(
            "metrics",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "deterministic_checks",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("model_grade", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column(
            "actual_summary",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("failure_reason", sa.String(length=500), nullable=True),
        sa.Column("tokens_used", sa.Integer(), server_default="0", nullable=False),
        sa.Column(
            "estimated_cost_usd",
            sa.Numeric(precision=12, scale=6),
            server_default="0.000000",
            nullable=False,
        ),
        sa.Column("latency_ms", sa.Integer(), server_default="0", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_ai_evaluation_case_results"),
        sa.UniqueConstraint("firm_id", "id", name="uq_evres_firm_id"),
        sa.UniqueConstraint(
            "firm_id", "evaluation_run_id", "case_id", name="uq_evres_firm_run_case"
        ),
        sa.ForeignKeyConstraint(
            ["firm_id"], ["firms.id"], ondelete="RESTRICT", name="fk_evres_firm"
        ),
        sa.ForeignKeyConstraint(
            ["firm_id", "evaluation_run_id"],
            ["ai_evaluation_runs.firm_id", "ai_evaluation_runs.id"],
            ondelete="RESTRICT",
            name="fk_evres_run",
        ),
        sa.ForeignKeyConstraint(
            ["firm_id", "case_id"],
            ["ai_evaluation_cases.firm_id", "ai_evaluation_cases.id"],
            ondelete="RESTRICT",
            name="fk_evres_case",
        ),
        sa.CheckConstraint(
            "dimension IN ('extraction', 'rag', 'tool_calling', 'agent')",
            name="ck_ai_evaluation_case_results_dimension_valid",
        ),
        sa.CheckConstraint(
            "score >= 0 AND score <= 1",
            name="ck_ai_evaluation_case_results_score_unit_interval",
        ),
        sa.CheckConstraint(
            "tokens_used >= 0",
            name="ck_ai_evaluation_case_results_tokens_non_negative",
        ),
        sa.CheckConstraint(
            "estimated_cost_usd >= 0",
            name="ck_ai_evaluation_case_results_cost_non_negative",
        ),
        sa.CheckConstraint(
            "latency_ms >= 0",
            name="ck_ai_evaluation_case_results_latency_non_negative",
        ),
    )
    op.create_index(
        "ix_evres_firm_run",
        "ai_evaluation_case_results",
        ["firm_id", "evaluation_run_id", "created_at"],
    )

    _apply_tenant_rls("ai_execution_traces", grant_update=False)
    _apply_tenant_rls("ai_evaluation_datasets", grant_update=True)
    _apply_tenant_rls("ai_evaluation_cases", grant_update=True)
    _apply_tenant_rls("ai_evaluation_runs", grant_update=True)
    _apply_tenant_rls("ai_evaluation_case_results", grant_update=False)

    op.execute(
        """
        CREATE TRIGGER trg_ai_execution_traces_immutable
        BEFORE UPDATE OR DELETE ON ai_execution_traces
        FOR EACH ROW
        EXECUTE FUNCTION cv_p5_immutable_provenance()
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_ai_evaluation_case_results_immutable
        BEFORE UPDATE OR DELETE ON ai_evaluation_case_results
        FOR EACH ROW
        EXECUTE FUNCTION cv_p5_immutable_provenance()
        """
    )


def downgrade() -> None:
    op.execute(
        "DROP TRIGGER IF EXISTS trg_ai_evaluation_case_results_immutable ON ai_evaluation_case_results"
    )
    op.execute(
        "DROP TRIGGER IF EXISTS trg_ai_execution_traces_immutable ON ai_execution_traces"
    )

    _drop_tenant_rls("ai_evaluation_case_results")
    _drop_tenant_rls("ai_evaluation_runs")
    _drop_tenant_rls("ai_evaluation_cases")
    _drop_tenant_rls("ai_evaluation_datasets")
    _drop_tenant_rls("ai_execution_traces")

    op.drop_index("ix_evres_firm_run", table_name="ai_evaluation_case_results")
    op.drop_table("ai_evaluation_case_results")

    op.drop_index("ix_evruns_firm_dataset", table_name="ai_evaluation_runs")
    op.drop_index("ix_evruns_firm_dim_created", table_name="ai_evaluation_runs")
    op.drop_table("ai_evaluation_runs")

    op.drop_index("ix_evcases_firm_dataset", table_name="ai_evaluation_cases")
    op.drop_table("ai_evaluation_cases")

    op.drop_index("ix_evds_firm_dimension", table_name="ai_evaluation_datasets")
    op.drop_table("ai_evaluation_datasets")

    op.drop_index("ix_aitraces_firm_op_status", table_name="ai_execution_traces")
    op.drop_index("ix_aitraces_firm_workflow", table_name="ai_execution_traces")
    op.drop_index("ix_aitraces_firm_correlation", table_name="ai_execution_traces")
    op.drop_index("ix_aitraces_firm_created", table_name="ai_execution_traces")
    op.drop_table("ai_execution_traces")
