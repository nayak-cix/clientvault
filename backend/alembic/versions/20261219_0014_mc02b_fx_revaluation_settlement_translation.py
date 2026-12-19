"""MC-02B Phases 4, 5, 7: FX revaluation runs, settlement allocations, and presentation translation runs.

Revision ID: 20261219_0014
Revises: 20261219_0013
Create Date: 2026-12-19 14:25:00+00:00
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20261219_0014"
down_revision: Union[str, None] = "20261219_0013"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TENANT_POLICY_EXPR = "firm_id = NULLIF(current_setting('app.current_firm_id', true), '')::uuid"


def _apply_tenant_rls(table_name: str, *, allow_update: bool) -> None:
    op.execute(f"ALTER TABLE {table_name} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {table_name} FORCE ROW LEVEL SECURITY")
    op.execute(
        f"""
        CREATE POLICY rls_{table_name}_tenant_isolation ON {table_name}
        FOR ALL
        USING ({_TENANT_POLICY_EXPR})
        WITH CHECK ({_TENANT_POLICY_EXPR})
        """
    )
    if allow_update:
        op.execute(
            f"""
            DO $$
            BEGIN
                IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'clientvault_app') THEN
                    GRANT SELECT, INSERT, UPDATE ON {table_name} TO clientvault_app;
                    REVOKE DELETE ON {table_name} FROM clientvault_app;
                END IF;
            END $$;
            """
        )
    else:
        op.execute(
            f"""
            DO $$
            BEGIN
                IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'clientvault_app') THEN
                    GRANT SELECT, INSERT ON {table_name} TO clientvault_app;
                    REVOKE UPDATE, DELETE ON {table_name} FROM clientvault_app;
                END IF;
            END $$;
            """
        )


def _drop_tenant_rls(table_name: str) -> None:
    op.execute(
        f"""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'clientvault_app') THEN
                REVOKE ALL ON {table_name} FROM clientvault_app;
            END IF;
        END $$;
        """
    )
    op.execute(f"DROP POLICY IF EXISTS rls_{table_name}_tenant_isolation ON {table_name}")


def upgrade() -> None:
    # 1. Phase 4: fx_revaluation_runs & fx_revaluation_lines
    op.create_table(
        "fx_revaluation_runs",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("firm_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("client_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("period_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("valuation_date", sa.Date(), nullable=False),
        sa.Column("closing_rate_as_of", sa.DateTime(timezone=True), nullable=False),
        sa.Column("rate_source", sa.String(length=64), nullable=True),
        sa.Column("reversal_policy_applied", sa.String(length=32), nullable=False),
        sa.Column("idempotency_key", sa.String(length=160), nullable=False),
        sa.Column("functional_currency", sa.String(length=3), nullable=False),
        sa.Column("net_unrealized_fx_pnl", sa.Numeric(precision=18, scale=4), server_default=sa.text("0.0000"), nullable=False),
        sa.Column("net_unrealized_fx_oci", sa.Numeric(precision=18, scale=4), server_default=sa.text("0.0000"), nullable=False),
        sa.Column("status", sa.String(length=32), server_default=sa.text("'draft'"), nullable=False),
        sa.Column("journal_entry_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("reversal_journal_entry_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_by_membership_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("approved_by_membership_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("posted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("timezone('UTC', now())"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("timezone('UTC', now())"), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_fx_revaluation_runs"),
        sa.UniqueConstraint("firm_id", "id", name="uq_fxrev_firm_id"),
        sa.UniqueConstraint("firm_id", "idempotency_key", name="uq_fxrev_firm_idempotency_key"),
        sa.ForeignKeyConstraint(["firm_id"], ["firms.id"], ondelete="RESTRICT", name="fk_fxrev_firm"),
        sa.ForeignKeyConstraint(["firm_id", "client_id"], ["clients.firm_id", "clients.id"], ondelete="RESTRICT", name="fk_fxrev_client"),
        sa.ForeignKeyConstraint(["firm_id", "period_id"], ["accounting_periods.firm_id", "accounting_periods.id"], ondelete="RESTRICT", name="fk_fxrev_period"),
        sa.ForeignKeyConstraint(["firm_id", "journal_entry_id"], ["journal_entries.firm_id", "journal_entries.id"], ondelete="RESTRICT", name="fk_fxrev_je"),
        sa.ForeignKeyConstraint(["firm_id", "reversal_journal_entry_id"], ["journal_entries.firm_id", "journal_entries.id"], ondelete="RESTRICT", name="fk_fxrev_rev_je"),
        sa.ForeignKeyConstraint(["firm_id", "created_by_membership_id"], ["firm_memberships.firm_id", "firm_memberships.id"], ondelete="RESTRICT", name="fk_fxrev_creator"),
        sa.ForeignKeyConstraint(["firm_id", "approved_by_membership_id"], ["firm_memberships.firm_id", "firm_memberships.id"], ondelete="RESTRICT", name="fk_fxrev_approver"),
        sa.CheckConstraint("functional_currency ~ '^[A-Z]{3}$'", name="ck_fx_revaluation_runs_func_ccy_iso"),
        sa.CheckConstraint("status IN ('draft', 'pending_approval', 'posted', 'reversed', 'cancelled')", name="ck_fx_revaluation_runs_status_valid"),
        sa.CheckConstraint("reversal_policy_applied IN ('no_reversal_cumulative', 'auto_reverse_next_period')", name="ck_fx_revaluation_runs_reversal_policy_valid"),
    )
    op.create_index(
        "uq_fxrev_posted_reversal_je",
        "fx_revaluation_runs",
        ["firm_id", "reversal_journal_entry_id"],
        unique=True,
        postgresql_where=sa.text("reversal_journal_entry_id IS NOT NULL"),
    )
    op.create_index(
        "ix_fxrev_firm_client_period",
        "fx_revaluation_runs",
        ["firm_id", "client_id", "period_id", "valuation_date"],
    )
    _apply_tenant_rls("fx_revaluation_runs", allow_update=True)

    op.create_table(
        "fx_revaluation_lines",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("firm_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("revaluation_run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("client_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("gl_account_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("foreign_currency", sa.String(length=3), nullable=False),
        sa.Column("foreign_balance_signed", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("prior_carrying_functional", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("remeasured_functional", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("unrealized_fx_delta", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("oci_or_pnl", sa.String(length=16), nullable=False),
        sa.Column("fx_rate_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("applied_rate", sa.Numeric(precision=24, scale=12), nullable=False),
        sa.Column("conversion_direction", sa.String(length=16), nullable=False),
        sa.Column("rate_source", sa.String(length=64), nullable=False),
        sa.Column("rate_effective_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("timezone('UTC', now())"), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_fx_revaluation_lines"),
        sa.UniqueConstraint("firm_id", "revaluation_run_id", "gl_account_id", "foreign_currency", name="uq_fxrevl_run_acc_ccy"),
        sa.ForeignKeyConstraint(["firm_id", "revaluation_run_id"], ["fx_revaluation_runs.firm_id", "fx_revaluation_runs.id"], ondelete="RESTRICT", name="fk_fxrevl_run"),
        sa.ForeignKeyConstraint(["firm_id", "client_id"], ["clients.firm_id", "clients.id"], ondelete="RESTRICT", name="fk_fxrevl_client"),
        sa.ForeignKeyConstraint(["firm_id", "gl_account_id"], ["chart_of_accounts.firm_id", "chart_of_accounts.id"], ondelete="RESTRICT", name="fk_fxrevl_coa"),
        sa.ForeignKeyConstraint(["firm_id", "fx_rate_id"], ["fx_rates.firm_id", "fx_rates.id"], ondelete="RESTRICT", name="fk_fxrevl_rate"),
        sa.CheckConstraint("foreign_currency ~ '^[A-Z]{3}$'", name="ck_fx_revaluation_lines_ccy_iso"),
        sa.CheckConstraint("applied_rate > 0", name="ck_fx_revaluation_lines_rate_positive"),
        sa.CheckConstraint("conversion_direction IN ('direct', 'inverse')", name="ck_fx_revaluation_lines_dir_valid"),
        sa.CheckConstraint("oci_or_pnl IN ('pnl', 'oci')", name="ck_fx_revaluation_lines_oci_or_pnl_valid"),
    )
    _apply_tenant_rls("fx_revaluation_lines", allow_update=False)
    op.execute(
        """
        CREATE TRIGGER trg_fx_revaluation_lines_immutable
        BEFORE UPDATE OR DELETE ON fx_revaluation_lines
        FOR EACH ROW EXECUTE FUNCTION cv_p5_immutable_provenance()
        """
    )

    # 2. Phase 5: settlement_allocations (immutable, prevents over-allocation & duplicate realized FX)
    op.create_table(
        "settlement_allocations",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("firm_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("client_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("period_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("idempotency_key", sa.String(length=160), nullable=False),
        sa.Column("origin_ledger_entry_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("origin_transaction_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("settlement_transaction_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("settlement_journal_entry_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("settlement_date", sa.Date(), nullable=False),
        sa.Column("original_currency", sa.String(length=3), nullable=False),
        sa.Column("functional_currency", sa.String(length=3), nullable=False),
        sa.Column("allocated_original_amount", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("carrying_basis_policy", sa.String(length=32), nullable=False),
        sa.Column("derecognized_carrying_functional", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("settlement_functional_amount", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("realized_fx_diff_functional", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("fx_rate_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("settlement_applied_rate", sa.Numeric(precision=24, scale=12), nullable=False),
        sa.Column("conversion_direction", sa.String(length=16), nullable=False),
        sa.Column("rate_source", sa.String(length=64), nullable=True),
        sa.Column("rate_effective_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by_membership_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("timezone('UTC', now())"), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_settlement_allocations"),
        sa.UniqueConstraint("firm_id", "id", name="uq_setalloc_firm_id"),
        sa.UniqueConstraint("firm_id", "idempotency_key", name="uq_setalloc_firm_idempotency_key"),
        sa.ForeignKeyConstraint(["firm_id"], ["firms.id"], ondelete="RESTRICT", name="fk_setalloc_firm"),
        sa.ForeignKeyConstraint(["firm_id", "client_id"], ["clients.firm_id", "clients.id"], ondelete="RESTRICT", name="fk_setalloc_client"),
        sa.ForeignKeyConstraint(["firm_id", "period_id"], ["accounting_periods.firm_id", "accounting_periods.id"], ondelete="RESTRICT", name="fk_setalloc_period"),
        sa.ForeignKeyConstraint(["firm_id", "origin_ledger_entry_id"], ["ledger_entries.firm_id", "ledger_entries.id"], ondelete="RESTRICT", name="fk_setalloc_origin_le"),
        sa.ForeignKeyConstraint(["firm_id", "origin_transaction_id"], ["transactions.firm_id", "transactions.id"], ondelete="RESTRICT", name="fk_setalloc_origin_tx"),
        sa.ForeignKeyConstraint(["firm_id", "settlement_transaction_id"], ["transactions.firm_id", "transactions.id"], ondelete="RESTRICT", name="fk_setalloc_settle_tx"),
        sa.ForeignKeyConstraint(["firm_id", "settlement_journal_entry_id"], ["journal_entries.firm_id", "journal_entries.id"], ondelete="RESTRICT", name="fk_setalloc_je"),
        sa.ForeignKeyConstraint(["firm_id", "fx_rate_id"], ["fx_rates.firm_id", "fx_rates.id"], ondelete="RESTRICT", name="fk_setalloc_rate"),
        sa.ForeignKeyConstraint(["firm_id", "created_by_membership_id"], ["firm_memberships.firm_id", "firm_memberships.id"], ondelete="RESTRICT", name="fk_setalloc_creator"),
        sa.CheckConstraint("allocated_original_amount > 0", name="ck_settlement_allocations_orig_positive"),
        sa.CheckConstraint("settlement_applied_rate > 0", name="ck_settlement_allocations_rate_positive"),
        sa.CheckConstraint("original_currency ~ '^[A-Z]{3}$'", name="ck_settlement_allocations_orig_ccy_iso"),
        sa.CheckConstraint("functional_currency ~ '^[A-Z]{3}$'", name="ck_settlement_allocations_func_ccy_iso"),
        sa.CheckConstraint("conversion_direction IN ('direct', 'inverse', 'identity')", name="ck_settlement_allocations_dir_valid"),
        sa.CheckConstraint("carrying_basis_policy IN ('no_reversal_cumulative', 'auto_reverse_next_period')", name="ck_settlement_allocations_basis_valid"),
    )
    op.create_index(
        "ix_setalloc_firm_origin_le",
        "settlement_allocations",
        ["firm_id", "origin_ledger_entry_id", "settlement_date"],
    )
    _apply_tenant_rls("settlement_allocations", allow_update=False)
    op.execute(
        """
        CREATE TRIGGER trg_settlement_allocations_immutable
        BEFORE UPDATE OR DELETE ON settlement_allocations
        FOR EACH ROW EXECUTE FUNCTION cv_p5_immutable_provenance()
        """
    )

    # 3. Phase 7: presentation_translation_runs & presentation_translation_lines (strictly non-mutating)
    op.create_table(
        "presentation_translation_runs",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("firm_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("client_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("period_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("consolidation_batch_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("idempotency_key", sa.String(length=160), nullable=False),
        sa.Column("as_of_date", sa.Date(), nullable=False),
        sa.Column("functional_currency", sa.String(length=3), nullable=False),
        sa.Column("presentation_currency", sa.String(length=3), nullable=False),
        sa.Column("income_expense_method", sa.String(length=24), nullable=False),
        sa.Column("closing_fx_rate_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("closing_applied_rate", sa.Numeric(precision=24, scale=12), nullable=False),
        sa.Column("average_fx_rate_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("average_applied_rate", sa.Numeric(precision=24, scale=12), nullable=True),
        sa.Column("total_assets_presentation", sa.Numeric(precision=18, scale=4), server_default=sa.text("0.0000"), nullable=False),
        sa.Column("total_liabilities_presentation", sa.Numeric(precision=18, scale=4), server_default=sa.text("0.0000"), nullable=False),
        sa.Column("total_equity_presentation", sa.Numeric(precision=18, scale=4), server_default=sa.text("0.0000"), nullable=False),
        sa.Column("net_income_presentation", sa.Numeric(precision=18, scale=4), server_default=sa.text("0.0000"), nullable=False),
        sa.Column("cta_oci_amount", sa.Numeric(precision=18, scale=4), server_default=sa.text("0.0000"), nullable=False),
        sa.Column("rate_source", sa.String(length=64), nullable=True),
        sa.Column("created_by_membership_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("timezone('UTC', now())"), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_presentation_translation_runs"),
        sa.UniqueConstraint("firm_id", "id", name="uq_ptrun_firm_id"),
        sa.UniqueConstraint("firm_id", "idempotency_key", name="uq_ptrun_firm_idempotency_key"),
        sa.ForeignKeyConstraint(["firm_id"], ["firms.id"], ondelete="RESTRICT", name="fk_ptrun_firm"),
        sa.ForeignKeyConstraint(["firm_id", "client_id"], ["clients.firm_id", "clients.id"], ondelete="RESTRICT", name="fk_ptrun_client"),
        sa.ForeignKeyConstraint(["firm_id", "period_id"], ["accounting_periods.firm_id", "accounting_periods.id"], ondelete="RESTRICT", name="fk_ptrun_period"),
        sa.ForeignKeyConstraint(["firm_id", "closing_fx_rate_id"], ["fx_rates.firm_id", "fx_rates.id"], ondelete="RESTRICT", name="fk_ptrun_close_rate"),
        sa.ForeignKeyConstraint(["firm_id", "average_fx_rate_id"], ["fx_rates.firm_id", "fx_rates.id"], ondelete="RESTRICT", name="fk_ptrun_avg_rate"),
        sa.ForeignKeyConstraint(["firm_id", "created_by_membership_id"], ["firm_memberships.firm_id", "firm_memberships.id"], ondelete="RESTRICT", name="fk_ptrun_creator"),
        sa.CheckConstraint("functional_currency ~ '^[A-Z]{3}$'", name="ck_presentation_translation_runs_func_ccy_iso"),
        sa.CheckConstraint("presentation_currency ~ '^[A-Z]{3}$'", name="ck_presentation_translation_runs_pres_ccy_iso"),
        sa.CheckConstraint("closing_applied_rate > 0", name="ck_presentation_translation_runs_close_rate_pos"),
        sa.CheckConstraint("average_applied_rate IS NULL OR average_applied_rate > 0", name="ck_presentation_translation_runs_avg_rate_pos"),
        sa.CheckConstraint("income_expense_method IN ('transaction_date', 'period_average')", name="ck_presentation_translation_runs_ie_method_valid"),
    )
    op.create_index(
        "ix_ptrun_firm_client_period",
        "presentation_translation_runs",
        ["firm_id", "client_id", "period_id", "presentation_currency"],
    )
    op.create_index(
        "ix_ptrun_firm_consol_batch",
        "presentation_translation_runs",
        ["firm_id", "consolidation_batch_id"],
    )
    _apply_tenant_rls("presentation_translation_runs", allow_update=False)
    op.execute(
        """
        CREATE TRIGGER trg_presentation_translation_runs_immutable
        BEFORE UPDATE OR DELETE ON presentation_translation_runs
        FOR EACH ROW EXECUTE FUNCTION cv_p5_immutable_provenance()
        """
    )

    op.create_table(
        "presentation_translation_lines",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("firm_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("translation_run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("client_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("gl_account_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("account_type", sa.String(length=32), nullable=False),
        sa.Column("functional_balance_signed", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("presentation_balance_signed", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("rate_basis", sa.String(length=24), nullable=False),
        sa.Column("applied_rate", sa.Numeric(precision=24, scale=12), nullable=False),
        sa.Column("fx_rate_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("conversion_direction", sa.String(length=16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("timezone('UTC', now())"), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_presentation_translation_lines"),
        sa.UniqueConstraint("firm_id", "translation_run_id", "gl_account_id", name="uq_ptline_run_acc"),
        sa.ForeignKeyConstraint(["firm_id", "translation_run_id"], ["presentation_translation_runs.firm_id", "presentation_translation_runs.id"], ondelete="RESTRICT", name="fk_ptline_run"),
        sa.ForeignKeyConstraint(["firm_id", "client_id"], ["clients.firm_id", "clients.id"], ondelete="RESTRICT", name="fk_ptline_client"),
        sa.ForeignKeyConstraint(["firm_id", "gl_account_id"], ["chart_of_accounts.firm_id", "chart_of_accounts.id"], ondelete="RESTRICT", name="fk_ptline_coa"),
        sa.ForeignKeyConstraint(["firm_id", "fx_rate_id"], ["fx_rates.firm_id", "fx_rates.id"], ondelete="RESTRICT", name="fk_ptline_rate"),
        sa.CheckConstraint("rate_basis IN ('closing', 'average', 'transaction_date', 'historical', 'identity')", name="ck_presentation_translation_lines_rate_basis_valid"),
        sa.CheckConstraint("conversion_direction IN ('direct', 'inverse', 'identity')", name="ck_presentation_translation_lines_dir_valid"),
        sa.CheckConstraint("applied_rate > 0", name="ck_presentation_translation_lines_rate_pos"),
    )
    _apply_tenant_rls("presentation_translation_lines", allow_update=False)
    op.execute(
        """
        CREATE TRIGGER trg_presentation_translation_lines_immutable
        BEFORE UPDATE OR DELETE ON presentation_translation_lines
        FOR EACH ROW EXECUTE FUNCTION cv_p5_immutable_provenance()
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_presentation_translation_lines_immutable ON presentation_translation_lines")
    _drop_tenant_rls("presentation_translation_lines")
    op.drop_table("presentation_translation_lines")

    op.execute("DROP TRIGGER IF EXISTS trg_presentation_translation_runs_immutable ON presentation_translation_runs")
    _drop_tenant_rls("presentation_translation_runs")
    op.drop_index("ix_ptrun_firm_consol_batch", table_name="presentation_translation_runs")
    op.drop_index("ix_ptrun_firm_client_period", table_name="presentation_translation_runs")
    op.drop_table("presentation_translation_runs")

    op.execute("DROP TRIGGER IF EXISTS trg_settlement_allocations_immutable ON settlement_allocations")
    _drop_tenant_rls("settlement_allocations")
    op.drop_index("ix_setalloc_firm_origin_le", table_name="settlement_allocations")
    op.drop_table("settlement_allocations")

    op.execute("DROP TRIGGER IF EXISTS trg_fx_revaluation_lines_immutable ON fx_revaluation_lines")
    _drop_tenant_rls("fx_revaluation_lines")
    op.drop_table("fx_revaluation_lines")

    _drop_tenant_rls("fx_revaluation_runs")
    op.drop_index("ix_fxrev_firm_client_period", table_name="fx_revaluation_runs")
    op.drop_index("uq_fxrev_posted_reversal_je", table_name="fx_revaluation_runs")
    op.drop_table("fx_revaluation_runs")
