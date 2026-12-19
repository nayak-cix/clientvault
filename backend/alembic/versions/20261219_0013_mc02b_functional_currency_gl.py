"""MC-02B Phase 2: Functional-currency general ledger, CoA monetary classification, entity FX policy, and journal balancing.

Revision ID: 20261219_0013
Revises: 20261218_0012
Create Date: 2026-12-19 14:15:00+00:00
"""

from __future__ import annotations

import uuid
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20261219_0013"
down_revision: Union[str, None] = "20261218_0012"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TENANT_POLICY_EXPR = "firm_id = NULLIF(current_setting('app.current_firm_id', true), '')::uuid"

_ROLE_IDS = {
    "firm_admin": uuid.UUID("10000000-0000-4000-8000-000000000001"),
    "partner_approver": uuid.UUID("10000000-0000-4000-8000-000000000002"),
    "senior_accountant": uuid.UUID("10000000-0000-4000-8000-000000000003"),
    "staff_preparer": uuid.UUID("10000000-0000-4000-8000-000000000004"),
    "read_only_auditor": uuid.UUID("10000000-0000-4000-8000-000000000005"),
}

_PERM_DEFS: tuple[tuple[str, str, str], ...] = (
    ("journals:read", "ledger", "Read functional-currency journal entries and ledger lines."),
    ("journals:create", "ledger", "Create draft functional-currency journal entries."),
    ("journals:post", "ledger", "Approve and post functional-currency journal entries."),
    ("journals:reverse", "ledger", "Reverse posted functional-currency journal entries."),
    ("fx:revalue", "fx", "Prepare and execute period-end FX monetary revaluations."),
    ("fx:policy_manage", "fx", "Configure entity FX accounting policies and CoA monetary classifications."),
    ("reporting:translate", "reporting", "Run functional-to-presentation currency financial statement translations."),
)

_ROLE_PERM_MATRIX: dict[str, tuple[str, ...]] = {
    "firm_admin": tuple(code for code, _, _ in _PERM_DEFS),
    "partner_approver": tuple(code for code, _, _ in _PERM_DEFS),
    "senior_accountant": (
        "journals:read",
        "journals:create",
        "fx:revalue",
        "reporting:translate",
    ),
    "staff_preparer": (
        "journals:read",
        "journals:create",
    ),
    "read_only_auditor": (
        "journals:read",
    ),
}


def _apply_tenant_rls(table_name: str) -> None:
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


def _seed_mc02b_permissions() -> None:
    perm_ids = {
        code: uuid.uuid5(uuid.NAMESPACE_DNS, f"clientvault.perm.{code}")
        for code, _, _ in _PERM_DEFS
    }
    permissions_table = sa.table(
        "permissions",
        sa.column("id", postgresql.UUID(as_uuid=True)),
        sa.column("code", sa.String),
        sa.column("domain", sa.String),
        sa.column("description", sa.Text),
    )
    rp_table = sa.table(
        "role_permissions",
        sa.column("role_id", postgresql.UUID(as_uuid=True)),
        sa.column("permission_id", postgresql.UUID(as_uuid=True)),
    )
    op.bulk_insert(
        permissions_table,
        [
            {"id": perm_ids[code], "code": code, "domain": domain, "description": desc}
            for code, domain, desc in _PERM_DEFS
        ],
    )
    # role_permissions has FORCE ROW LEVEL SECURITY enabled by migration 0003 for firm custom roles.
    # Temporarily disable FORCE RLS while seeding immutable system-role permissions as table owner.
    op.execute("ALTER TABLE role_permissions NO FORCE ROW LEVEL SECURITY")
    op.bulk_insert(
        rp_table,
        [
            {"role_id": _ROLE_IDS[role_code], "permission_id": perm_ids[p_code]}
            for role_code, p_codes in _ROLE_PERM_MATRIX.items()
            for p_code in p_codes
        ],
    )
    op.execute("ALTER TABLE role_permissions FORCE ROW LEVEL SECURITY")


def _remove_mc02b_permissions() -> None:
    codes_sql = ", ".join(f"'{code}'" for code, _, _ in _PERM_DEFS)
    op.execute("ALTER TABLE role_permissions NO FORCE ROW LEVEL SECURITY")
    op.execute(
        f"""
        DELETE FROM role_permissions
        WHERE permission_id IN (SELECT id FROM permissions WHERE code IN ({codes_sql}))
        """
    )
    op.execute("ALTER TABLE role_permissions FORCE ROW LEVEL SECURITY")
    op.execute(f"DELETE FROM permissions WHERE code IN ({codes_sql})")


def upgrade() -> None:
    # 1. Extend chart_of_accounts with IAS 21 monetary/non-monetary classification (D3, D5, D8)
    op.add_column(
        "chart_of_accounts",
        sa.Column(
            "monetary_classification",
            sa.String(length=32),
            nullable=False,
            server_default=sa.text("'unclassified'"),
        ),
    )
    op.add_column(
        "chart_of_accounts",
        sa.Column(
            "fx_revalue_enabled",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )
    op.add_column(
        "chart_of_accounts",
        sa.Column(
            "fx_treatment_role",
            sa.String(length=32),
            nullable=False,
            server_default=sa.text("'none'"),
        ),
    )
    op.add_column(
        "chart_of_accounts",
        sa.Column(
            "historical_rate_tracking",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )
    op.add_column(
        "chart_of_accounts",
        sa.Column(
            "is_net_investment_item",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )
    op.create_check_constraint(
        "ck_chart_of_accounts_monetary_classification_valid",
        "chart_of_accounts",
        "monetary_classification IN ('monetary', 'non_monetary_historical', 'non_monetary_fair_value', 'not_applicable', 'unclassified')",
    )
    op.create_check_constraint(
        "ck_chart_of_accounts_fx_treatment_role_valid",
        "chart_of_accounts",
        "fx_treatment_role IN ('none', 'realized_gain_loss', 'unrealized_gain_loss', 'oci_translation_reserve', 'oci_fx_non_monetary', 'fx_rounding_variance')",
    )
    op.create_check_constraint(
        "ck_chart_of_accounts_revalue_requires_monetary",
        "chart_of_accounts",
        "NOT fx_revalue_enabled OR monetary_classification = 'monetary'",
    )

    # 2. Create entity_fx_policies (firm default client_id IS NULL + optional client override)
    op.create_table(
        "entity_fx_policies",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("firm_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("client_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        # D1
        sa.Column(
            "allow_legacy_single_sided_posting",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
        # D4
        sa.Column(
            "revaluation_reversal_policy",
            sa.String(length=32),
            server_default=sa.text("'no_reversal_cumulative'"),
            nullable=False,
        ),
        # D5
        sa.Column(
            "non_monetary_fx_oci_enabled",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        # D6
        sa.Column(
            "spot_rate_max_age_hours",
            sa.Integer(),
            server_default=sa.text("72"),
            nullable=True,
        ),
        sa.Column(
            "closing_rate_max_age_hours",
            sa.Integer(),
            server_default=sa.text("24"),
            nullable=True,
        ),
        sa.Column("preferred_rate_source", sa.String(length=64), nullable=True),
        sa.Column(
            "allow_inverse_rates",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
        # D7
        sa.Column(
            "allow_cross_currency_gl_posting",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
        # D8
        sa.Column(
            "rounding_policy",
            sa.String(length=24),
            server_default=sa.text("'ROUND_HALF_UP'"),
            nullable=False,
        ),
        sa.Column(
            "max_rounding_residual_abs",
            sa.Numeric(precision=18, scale=4),
            nullable=True,
        ),
        # D9
        sa.Column(
            "require_revaluation_before_close",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        # D10
        sa.Column(
            "auto_post_requires_approval",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
        # Presentation translation / IAS 29 guard
        sa.Column(
            "income_expense_translation_method",
            sa.String(length=24),
            server_default=sa.text("'transaction_date'"),
            nullable=False,
        ),
        sa.Column(
            "hyperinflation_flag",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        # Role-mapped GL accounts (nullable until configured per entity)
        sa.Column(
            "default_unrealized_fx_gl_account_id",
            postgresql.UUID(as_uuid=True),
            nullable=True,
        ),
        sa.Column(
            "default_realized_fx_gl_account_id",
            postgresql.UUID(as_uuid=True),
            nullable=True,
        ),
        sa.Column(
            "default_oci_translation_gl_account_id",
            postgresql.UUID(as_uuid=True),
            nullable=True,
        ),
        sa.Column(
            "default_oci_non_monetary_gl_account_id",
            postgresql.UUID(as_uuid=True),
            nullable=True,
        ),
        sa.Column(
            "default_rounding_gl_account_id",
            postgresql.UUID(as_uuid=True),
            nullable=True,
        ),
        sa.Column(
            "updated_by_membership_id",
            postgresql.UUID(as_uuid=True),
            nullable=True,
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
        sa.PrimaryKeyConstraint("id", name="pk_entity_fx_policies"),
        sa.UniqueConstraint("firm_id", "id", name="uq_efxp_firm_id"),
        sa.ForeignKeyConstraint(["firm_id"], ["firms.id"], ondelete="RESTRICT", name="fk_efxp_firm"),
        sa.ForeignKeyConstraint(["firm_id", "client_id"], ["clients.firm_id", "clients.id"], ondelete="RESTRICT", name="fk_efxp_client"),
        sa.ForeignKeyConstraint(["firm_id", "default_unrealized_fx_gl_account_id"], ["chart_of_accounts.firm_id", "chart_of_accounts.id"], ondelete="RESTRICT", name="fk_efxp_unrealized_gl"),
        sa.ForeignKeyConstraint(["firm_id", "default_realized_fx_gl_account_id"], ["chart_of_accounts.firm_id", "chart_of_accounts.id"], ondelete="RESTRICT", name="fk_efxp_realized_gl"),
        sa.ForeignKeyConstraint(["firm_id", "default_oci_translation_gl_account_id"], ["chart_of_accounts.firm_id", "chart_of_accounts.id"], ondelete="RESTRICT", name="fk_efxp_oci_trans_gl"),
        sa.ForeignKeyConstraint(["firm_id", "default_oci_non_monetary_gl_account_id"], ["chart_of_accounts.firm_id", "chart_of_accounts.id"], ondelete="RESTRICT", name="fk_efxp_oci_nonmon_gl"),
        sa.ForeignKeyConstraint(["firm_id", "default_rounding_gl_account_id"], ["chart_of_accounts.firm_id", "chart_of_accounts.id"], ondelete="RESTRICT", name="fk_efxp_rounding_gl"),
        sa.ForeignKeyConstraint(["firm_id", "updated_by_membership_id"], ["firm_memberships.firm_id", "firm_memberships.id"], ondelete="RESTRICT", name="fk_efxp_actor"),
        sa.CheckConstraint("version >= 1", name="ck_entity_fx_policies_version_positive"),
        sa.CheckConstraint(
            "revaluation_reversal_policy IN ('no_reversal_cumulative', 'auto_reverse_next_period')",
            name="ck_entity_fx_policies_reversal_policy_valid",
        ),
        sa.CheckConstraint(
            "spot_rate_max_age_hours IS NULL OR (spot_rate_max_age_hours >= 1 AND spot_rate_max_age_hours <= 8760)",
            name="ck_entity_fx_policies_spot_age_valid",
        ),
        sa.CheckConstraint(
            "closing_rate_max_age_hours IS NULL OR (closing_rate_max_age_hours >= 1 AND closing_rate_max_age_hours <= 8760)",
            name="ck_entity_fx_policies_closing_age_valid",
        ),
        sa.CheckConstraint(
            "rounding_policy IN ('ROUND_HALF_UP', 'ROUND_HALF_EVEN')",
            name="ck_entity_fx_policies_rounding_policy_valid",
        ),
        sa.CheckConstraint(
            "max_rounding_residual_abs IS NULL OR max_rounding_residual_abs >= 0",
            name="ck_entity_fx_policies_max_rounding_non_negative",
        ),
        sa.CheckConstraint(
            "income_expense_translation_method IN ('transaction_date', 'period_average')",
            name="ck_entity_fx_policies_ie_method_valid",
        ),
    )
    op.create_index(
        "uq_efxp_firm_default_active",
        "entity_fx_policies",
        ["firm_id"],
        unique=True,
        postgresql_where=sa.text("client_id IS NULL AND is_active = true"),
    )
    op.create_index(
        "uq_efxp_client_active",
        "entity_fx_policies",
        ["firm_id", "client_id"],
        unique=True,
        postgresql_where=sa.text("client_id IS NOT NULL AND is_active = true"),
    )
    _apply_tenant_rls("entity_fx_policies")

    # 3. Create journal_entries header table (double-entry, append-only post-posting, immutable requires_approval + SoD)
    op.create_table(
        "journal_entries",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("firm_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("client_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("period_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("journal_ref", sa.String(length=120), nullable=False),
        sa.Column("idempotency_key", sa.String(length=160), nullable=False),
        sa.Column("entry_kind", sa.String(length=32), nullable=False),
        sa.Column("entry_date", sa.Date(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("functional_currency", sa.String(length=3), nullable=False),
        sa.Column(
            "total_functional_debit",
            sa.Numeric(precision=18, scale=4),
            server_default=sa.text("0.0000"),
            nullable=False,
        ),
        sa.Column(
            "total_functional_credit",
            sa.Numeric(precision=18, scale=4),
            server_default=sa.text("0.0000"),
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.String(length=32),
            server_default=sa.text("'draft'"),
            nullable=False,
        ),
        sa.Column(
            "requires_approval",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
        sa.Column(
            "is_legacy_single_sided",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column("source_object_type", sa.String(length=40), nullable=True),
        sa.Column("source_object_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("reverses_journal_entry_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("supersedes_journal_entry_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_by_membership_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("approved_by_membership_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("approval_rationale", sa.Text(), nullable=True),
        sa.Column("posted_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.PrimaryKeyConstraint("id", name="pk_journal_entries"),
        sa.UniqueConstraint("firm_id", "id", name="uq_je_firm_id"),
        sa.UniqueConstraint("firm_id", "idempotency_key", name="uq_je_firm_idempotency_key"),
        sa.UniqueConstraint("firm_id", "client_id", "journal_ref", name="uq_je_firm_client_ref"),
        sa.ForeignKeyConstraint(["firm_id"], ["firms.id"], ondelete="RESTRICT", name="fk_je_firm"),
        sa.ForeignKeyConstraint(["firm_id", "client_id"], ["clients.firm_id", "clients.id"], ondelete="RESTRICT", name="fk_je_client"),
        sa.ForeignKeyConstraint(["firm_id", "period_id"], ["accounting_periods.firm_id", "accounting_periods.id"], ondelete="RESTRICT", name="fk_je_period"),
        sa.ForeignKeyConstraint(["firm_id", "reverses_journal_entry_id"], ["journal_entries.firm_id", "journal_entries.id"], ondelete="RESTRICT", name="fk_je_reverses"),
        sa.ForeignKeyConstraint(["firm_id", "supersedes_journal_entry_id"], ["journal_entries.firm_id", "journal_entries.id"], ondelete="RESTRICT", name="fk_je_supersedes"),
        sa.ForeignKeyConstraint(["firm_id", "created_by_membership_id"], ["firm_memberships.firm_id", "firm_memberships.id"], ondelete="RESTRICT", name="fk_je_creator"),
        sa.ForeignKeyConstraint(["firm_id", "approved_by_membership_id"], ["firm_memberships.firm_id", "firm_memberships.id"], ondelete="RESTRICT", name="fk_je_approver"),
        sa.CheckConstraint(
            "entry_kind IN ('standard', 'initial_recognition', 'revaluation', 'revaluation_reversal', 'settlement', 'realized_fx', 'correction', 'opening_balance')",
            name="ck_journal_entries_entry_kind_valid",
        ),
        sa.CheckConstraint(
            "status IN ('draft', 'pending_approval', 'posted', 'reversed', 'superseded')",
            name="ck_journal_entries_status_valid",
        ),
        sa.CheckConstraint(
            "functional_currency ~ '^[A-Z]{3}$'",
            name="ck_journal_entries_functional_currency_iso",
        ),
        sa.CheckConstraint(
            "total_functional_debit >= 0 AND total_functional_credit >= 0",
            name="ck_journal_entries_totals_non_negative",
        ),
        sa.CheckConstraint(
            "char_length(trim(description)) > 0",
            name="ck_journal_entries_description_present",
        ),
        sa.CheckConstraint(
            "NOT requires_approval OR approved_by_membership_id IS NULL OR approved_by_membership_id <> created_by_membership_id",
            name="ck_journal_entries_separation_of_duties",
        ),
        sa.CheckConstraint(
            "NOT requires_approval OR status NOT IN ('posted', 'reversed') OR approved_by_membership_id IS NOT NULL",
            name="ck_journal_entries_posted_requires_approval",
        ),
        sa.CheckConstraint(
            "status NOT IN ('posted', 'reversed') OR is_legacy_single_sided = true OR (total_functional_debit = total_functional_credit AND total_functional_debit > 0)",
            name="ck_journal_entries_balanced_posted",
        ),
    )
    op.create_index(
        "ix_je_firm_client_period_date",
        "journal_entries",
        ["firm_id", "client_id", "period_id", "entry_date"],
    )
    op.create_index(
        "ix_je_firm_status_kind",
        "journal_entries",
        ["firm_id", "status", "entry_kind"],
    )
    _apply_tenant_rls("journal_entries")

    # 4. Extend ledger_entries additively with functional-currency amounts & FX provenance
    op.add_column("ledger_entries", sa.Column("journal_entry_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.add_column("ledger_entries", sa.Column("line_number", sa.Integer(), nullable=True))
    op.add_column("ledger_entries", sa.Column("transaction_currency", sa.String(length=3), nullable=True))
    op.add_column("ledger_entries", sa.Column("transaction_debit_amount", sa.Numeric(precision=18, scale=4), nullable=True))
    op.add_column("ledger_entries", sa.Column("transaction_credit_amount", sa.Numeric(precision=18, scale=4), nullable=True))
    op.add_column("ledger_entries", sa.Column("functional_currency", sa.String(length=3), nullable=True))
    op.add_column("ledger_entries", sa.Column("functional_debit_amount", sa.Numeric(precision=18, scale=4), nullable=True))
    op.add_column("ledger_entries", sa.Column("functional_credit_amount", sa.Numeric(precision=18, scale=4), nullable=True))
    op.add_column("ledger_entries", sa.Column("fx_rate_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.add_column("ledger_entries", sa.Column("applied_rate", sa.Numeric(precision=24, scale=12), nullable=True))
    op.add_column("ledger_entries", sa.Column("conversion_direction", sa.String(length=16), nullable=True))
    op.add_column("ledger_entries", sa.Column("rate_source", sa.String(length=64), nullable=True))
    op.add_column("ledger_entries", sa.Column("rate_type", sa.String(length=32), nullable=True))
    op.add_column("ledger_entries", sa.Column("rate_effective_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("ledger_entries", sa.Column("historical_fx_rate_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.add_column("ledger_entries", sa.Column("historical_applied_rate", sa.Numeric(precision=24, scale=12), nullable=True))
    op.add_column("ledger_entries", sa.Column("fx_snapshot_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.add_column("ledger_entries", sa.Column("oci_or_pnl", sa.String(length=16), nullable=True))
    op.add_column("ledger_entries", sa.Column("is_monetary_line", sa.Boolean(), nullable=True))
    op.add_column("ledger_entries", sa.Column("settlement_group_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.add_column("ledger_entries", sa.Column("is_legacy_single_sided", sa.Boolean(), server_default=sa.text("false"), nullable=False))
    op.add_column("ledger_entries", sa.Column("is_rounding_plug", sa.Boolean(), server_default=sa.text("false"), nullable=False))

    op.create_foreign_key(
        "fk_le_journal_entry",
        "ledger_entries",
        "journal_entries",
        ["firm_id", "journal_entry_id"],
        ["firm_id", "id"],
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        "fk_le_fx_rate",
        "ledger_entries",
        "fx_rates",
        ["firm_id", "fx_rate_id"],
        ["firm_id", "id"],
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        "fk_le_historical_fx_rate",
        "ledger_entries",
        "fx_rates",
        ["firm_id", "historical_fx_rate_id"],
        ["firm_id", "id"],
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        "fk_le_fx_snapshot",
        "ledger_entries",
        "fx_translation_snapshots",
        ["firm_id", "fx_snapshot_id"],
        ["firm_id", "id"],
        ondelete="RESTRICT",
    )

    op.create_check_constraint(
        "ck_ledger_entries_tx_currency_iso",
        "ledger_entries",
        "transaction_currency IS NULL OR transaction_currency ~ '^[A-Z]{3}$'",
    )
    op.create_check_constraint(
        "ck_ledger_entries_func_currency_iso",
        "ledger_entries",
        "functional_currency IS NULL OR functional_currency ~ '^[A-Z]{3}$'",
    )
    op.create_check_constraint(
        "ck_ledger_entries_tx_amounts_non_negative",
        "ledger_entries",
        "(transaction_debit_amount IS NULL OR transaction_debit_amount >= 0) AND (transaction_credit_amount IS NULL OR transaction_credit_amount >= 0)",
    )
    op.create_check_constraint(
        "ck_ledger_entries_func_amounts_non_negative",
        "ledger_entries",
        "(functional_debit_amount IS NULL OR functional_debit_amount >= 0) AND (functional_credit_amount IS NULL OR functional_credit_amount >= 0)",
    )
    op.create_check_constraint(
        "ck_ledger_entries_func_single_sided",
        "ledger_entries",
        "functional_debit_amount IS NULL OR functional_credit_amount IS NULL OR "
        "((functional_debit_amount > 0 AND functional_credit_amount = 0) OR "
        "(functional_credit_amount > 0 AND functional_debit_amount = 0))",
    )
    op.create_check_constraint(
        "ck_ledger_entries_applied_rate_positive",
        "ledger_entries",
        "applied_rate IS NULL OR applied_rate > 0",
    )
    op.create_check_constraint(
        "ck_ledger_entries_hist_rate_positive",
        "ledger_entries",
        "historical_applied_rate IS NULL OR historical_applied_rate > 0",
    )
    op.create_check_constraint(
        "ck_ledger_entries_conversion_direction_valid",
        "ledger_entries",
        "conversion_direction IS NULL OR conversion_direction IN ('direct', 'inverse', 'identity')",
    )
    op.create_check_constraint(
        "ck_ledger_entries_rate_type_valid",
        "ledger_entries",
        "rate_type IS NULL OR rate_type IN ('spot', 'closing', 'average', 'fixed_contract')",
    )
    op.create_check_constraint(
        "ck_ledger_entries_oci_or_pnl_valid",
        "ledger_entries",
        "oci_or_pnl IS NULL OR oci_or_pnl IN ('pnl', 'oci', 'equity', 'none')",
    )
    op.create_check_constraint(
        "ck_ledger_entries_line_number_positive",
        "ledger_entries",
        "line_number IS NULL OR line_number >= 1",
    )
    op.create_index(
        "uq_le_journal_line",
        "ledger_entries",
        ["firm_id", "journal_entry_id", "line_number"],
        unique=True,
        postgresql_where=sa.text("journal_entry_id IS NOT NULL AND line_number IS NOT NULL"),
    )
    op.create_index(
        "ix_le_firm_journal",
        "ledger_entries",
        ["firm_id", "journal_entry_id"],
    )

    # Safe backward-compatible backfill ONLY for legacy rows matching client functional currency.
    # Temporarily disable immutability trigger during migration backfill for posted legacy rows,
    # then re-enable immediately after populating purely additive NULL columns.
    op.execute("ALTER TABLE ledger_entries DISABLE TRIGGER trg_ledger_entries_immutable")
    op.execute(
        """
        UPDATE ledger_entries le
        SET
            transaction_currency = le.currency,
            transaction_debit_amount = le.debit_amount,
            transaction_credit_amount = le.credit_amount,
            functional_currency = c.functional_currency,
            functional_debit_amount = le.debit_amount,
            functional_credit_amount = le.credit_amount,
            applied_rate = 1.000000000000,
            conversion_direction = 'identity',
            is_legacy_single_sided = true
        FROM clients c
        WHERE le.firm_id = c.firm_id
          AND le.client_id = c.id
          AND le.currency = c.functional_currency
          AND le.journal_entry_id IS NULL
          AND le.functional_currency IS NULL
        """
    )
    op.execute(
        """
        UPDATE ledger_entries le
        SET
            transaction_currency = le.currency,
            transaction_debit_amount = le.debit_amount,
            transaction_credit_amount = le.credit_amount,
            is_legacy_single_sided = true
        WHERE le.journal_entry_id IS NULL
          AND le.transaction_currency IS NULL
        """
    )
    op.execute("ALTER TABLE ledger_entries ENABLE TRIGGER trg_ledger_entries_immutable")

    # 5. Update cv_enforce_financial_immutability() to protect new FX/functional columns on posted ledger_entries
    op.execute(
        """
        CREATE OR REPLACE FUNCTION cv_enforce_financial_immutability()
        RETURNS trigger AS $$
        BEGIN
            IF TG_OP = 'DELETE' THEN
                RAISE EXCEPTION 'Financial % records cannot be deleted; post an explicit reversal instead', TG_TABLE_NAME;
            END IF;

            IF TG_TABLE_NAME = 'transactions' THEN
                IF OLD.status IN ('posted', 'reconciled', 'reversed') THEN
                    IF NEW.amount IS DISTINCT FROM OLD.amount
                       OR NEW.currency IS DISTINCT FROM OLD.currency
                       OR NEW.direction IS DISTINCT FROM OLD.direction
                       OR NEW.transaction_date IS DISTINCT FROM OLD.transaction_date
                       OR NEW.external_transaction_ref IS DISTINCT FROM OLD.external_transaction_ref
                       OR NEW.raw_payload_hash IS DISTINCT FROM OLD.raw_payload_hash
                       OR NEW.financial_account_id IS DISTINCT FROM OLD.financial_account_id THEN
                        RAISE EXCEPTION 'Immutable financial fields on posted/reconciled transaction % cannot be modified', OLD.id;
                    END IF;
                END IF;
            ELSIF TG_TABLE_NAME = 'ledger_entries' THEN
                IF OLD.status IN ('posted', 'reversed') THEN
                    IF NEW.debit_amount IS DISTINCT FROM OLD.debit_amount
                       OR NEW.credit_amount IS DISTINCT FROM OLD.credit_amount
                       OR NEW.currency IS DISTINCT FROM OLD.currency
                       OR NEW.entry_date IS DISTINCT FROM OLD.entry_date
                       OR NEW.gl_account_id IS DISTINCT FROM OLD.gl_account_id
                       OR NEW.journal_entry_id IS DISTINCT FROM OLD.journal_entry_id
                       OR NEW.line_number IS DISTINCT FROM OLD.line_number
                       OR NEW.transaction_currency IS DISTINCT FROM OLD.transaction_currency
                       OR NEW.transaction_debit_amount IS DISTINCT FROM OLD.transaction_debit_amount
                       OR NEW.transaction_credit_amount IS DISTINCT FROM OLD.transaction_credit_amount
                       OR NEW.functional_currency IS DISTINCT FROM OLD.functional_currency
                       OR NEW.functional_debit_amount IS DISTINCT FROM OLD.functional_debit_amount
                       OR NEW.functional_credit_amount IS DISTINCT FROM OLD.functional_credit_amount
                       OR NEW.fx_rate_id IS DISTINCT FROM OLD.fx_rate_id
                       OR NEW.applied_rate IS DISTINCT FROM OLD.applied_rate
                       OR NEW.conversion_direction IS DISTINCT FROM OLD.conversion_direction
                       OR NEW.rate_source IS DISTINCT FROM OLD.rate_source
                       OR NEW.rate_type IS DISTINCT FROM OLD.rate_type
                       OR NEW.rate_effective_at IS DISTINCT FROM OLD.rate_effective_at
                       OR NEW.historical_fx_rate_id IS DISTINCT FROM OLD.historical_fx_rate_id
                       OR NEW.historical_applied_rate IS DISTINCT FROM OLD.historical_applied_rate
                       OR NEW.fx_snapshot_id IS DISTINCT FROM OLD.fx_snapshot_id
                       OR NEW.oci_or_pnl IS DISTINCT FROM OLD.oci_or_pnl
                       OR NEW.is_monetary_line IS DISTINCT FROM OLD.is_monetary_line
                       OR NEW.is_legacy_single_sided IS DISTINCT FROM OLD.is_legacy_single_sided
                       OR NEW.is_rounding_plug IS DISTINCT FROM OLD.is_rounding_plug THEN
                        RAISE EXCEPTION 'Immutable financial fields on posted ledger_entry % cannot be modified', OLD.id;
                    END IF;
                END IF;
            END IF;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )

    # 6. Immutable journal_entries trigger (requires_approval immutable at ALL statuses!)
    op.execute(
        """
        CREATE OR REPLACE FUNCTION cv_enforce_journal_immutability()
        RETURNS trigger AS $$
        BEGIN
            IF TG_OP = 'DELETE' THEN
                RAISE EXCEPTION 'Journal entries cannot be deleted; post an explicit reversal instead';
            END IF;

            IF NEW.firm_id IS DISTINCT FROM OLD.firm_id
               OR NEW.client_id IS DISTINCT FROM OLD.client_id
               OR NEW.period_id IS DISTINCT FROM OLD.period_id
               OR NEW.functional_currency IS DISTINCT FROM OLD.functional_currency
               OR NEW.entry_kind IS DISTINCT FROM OLD.entry_kind
               OR NEW.requires_approval IS DISTINCT FROM OLD.requires_approval
               OR NEW.is_legacy_single_sided IS DISTINCT FROM OLD.is_legacy_single_sided
               OR NEW.created_by_membership_id IS DISTINCT FROM OLD.created_by_membership_id
               OR NEW.idempotency_key IS DISTINCT FROM OLD.idempotency_key THEN
                RAISE EXCEPTION 'Immutable governance fields on journal_entry % cannot be modified', OLD.id;
            END IF;

            IF OLD.status IN ('posted', 'reversed', 'superseded') THEN
                IF NEW.entry_date IS DISTINCT FROM OLD.entry_date
                   OR NEW.description IS DISTINCT FROM OLD.description
                   OR NEW.journal_ref IS DISTINCT FROM OLD.journal_ref
                   OR NEW.total_functional_debit IS DISTINCT FROM OLD.total_functional_debit
                   OR NEW.total_functional_credit IS DISTINCT FROM OLD.total_functional_credit
                   OR NEW.reverses_journal_entry_id IS DISTINCT FROM OLD.reverses_journal_entry_id
                   OR NEW.supersedes_journal_entry_id IS DISTINCT FROM OLD.supersedes_journal_entry_id
                   OR NEW.source_object_type IS DISTINCT FROM OLD.source_object_type
                   OR NEW.source_object_id IS DISTINCT FROM OLD.source_object_id
                   OR NEW.approved_by_membership_id IS DISTINCT FROM OLD.approved_by_membership_id
                   OR NEW.approval_rationale IS DISTINCT FROM OLD.approval_rationale
                   OR NEW.posted_at IS DISTINCT FROM OLD.posted_at THEN
                    RAISE EXCEPTION 'Immutable financial fields on posted journal_entry % cannot be modified', OLD.id;
                END IF;
            END IF;

            NEW.updated_at = timezone('UTC', now());
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;

        CREATE TRIGGER trg_journal_entries_immutable
        BEFORE UPDATE OR DELETE ON journal_entries
        FOR EACH ROW EXECUTE FUNCTION cv_enforce_journal_immutability();
        """
    )

    # 7. Deferred double-entry functional-currency balance trigger on journal_entries & ledger_entries
    op.execute(
        """
        CREATE OR REPLACE FUNCTION cv_verify_journal_balance()
        RETURNS trigger AS $$
        DECLARE
            v_je_id uuid;
            v_firm_id uuid;
            v_je record;
            v_line_count integer;
            v_sum_dr numeric(18, 4);
            v_sum_cr numeric(18, 4);
            v_null_func integer;
            v_ccy_mismatch integer;
        BEGIN
            IF TG_TABLE_NAME = 'journal_entries' THEN
                v_je_id := NEW.id;
                v_firm_id := NEW.firm_id;
            ELSE
                IF TG_OP = 'DELETE' THEN
                    v_je_id := OLD.journal_entry_id;
                    v_firm_id := OLD.firm_id;
                ELSE
                    v_je_id := NEW.journal_entry_id;
                    v_firm_id := NEW.firm_id;
                END IF;
            END IF;

            IF v_je_id IS NULL THEN
                RETURN NULL;
            END IF;

            SELECT id, status, is_legacy_single_sided, functional_currency,
                   total_functional_debit, total_functional_credit
            INTO v_je
            FROM journal_entries
            WHERE firm_id = v_firm_id AND id = v_je_id;

            IF NOT FOUND THEN
                RETURN NULL;
            END IF;

            IF v_je.status NOT IN ('posted', 'reversed') OR v_je.is_legacy_single_sided THEN
                RETURN NULL;
            END IF;

            SELECT
                COUNT(*),
                COALESCE(SUM(functional_debit_amount), 0.0000),
                COALESCE(SUM(functional_credit_amount), 0.0000),
                COUNT(*) FILTER (
                    WHERE functional_currency IS NULL
                       OR functional_debit_amount IS NULL
                       OR functional_credit_amount IS NULL
                ),
                COUNT(*) FILTER (
                    WHERE functional_currency IS DISTINCT FROM v_je.functional_currency
                )
            INTO v_line_count, v_sum_dr, v_sum_cr, v_null_func, v_ccy_mismatch
            FROM ledger_entries
            WHERE firm_id = v_firm_id AND journal_entry_id = v_je_id;

            IF v_line_count < 2 THEN
                RAISE EXCEPTION 'Posted journal_entry % requires at least 2 ledger lines (found %)', v_je_id, v_line_count;
            END IF;
            IF v_null_func > 0 THEN
                RAISE EXCEPTION 'Posted journal_entry % contains ledger lines missing functional-currency amounts', v_je_id;
            END IF;
            IF v_ccy_mismatch > 0 THEN
                RAISE EXCEPTION 'Posted journal_entry % contains ledger lines whose functional_currency does not match %', v_je_id, v_je.functional_currency;
            END IF;
            IF v_sum_dr <> v_sum_cr THEN
                RAISE EXCEPTION 'Posted journal_entry % is unbalanced in functional currency: debit=% credit=%', v_je_id, v_sum_dr, v_sum_cr;
            END IF;
            IF v_sum_dr <> v_je.total_functional_debit OR v_sum_cr <> v_je.total_functional_credit THEN
                RAISE EXCEPTION 'Posted journal_entry % header totals (dr=%, cr=%) do not match line sums (dr=%, cr=%)',
                    v_je_id, v_je.total_functional_debit, v_je.total_functional_credit, v_sum_dr, v_sum_cr;
            END IF;

            RETURN NULL;
        END;
        $$ LANGUAGE plpgsql;

        CREATE CONSTRAINT TRIGGER trg_journal_balance_on_je
        AFTER INSERT OR UPDATE ON journal_entries
        DEFERRABLE INITIALLY DEFERRED
        FOR EACH ROW EXECUTE FUNCTION cv_verify_journal_balance();

        CREATE CONSTRAINT TRIGGER trg_journal_balance_on_le
        AFTER INSERT OR UPDATE OR DELETE ON ledger_entries
        DEFERRABLE INITIALLY DEFERRED
        FOR EACH ROW EXECUTE FUNCTION cv_verify_journal_balance();
        """
    )

    # 8. Extend approval_decisions.target_type CHECK constraint
    op.drop_constraint(
        "ck_approval_decisions_target_type_valid",
        "approval_decisions",
        type_="check",
    )
    op.create_check_constraint(
        "ck_approval_decisions_target_type_valid",
        "approval_decisions",
        "target_type IN ('exception_resolution', 'ledger_adjustment', 'period_close', 'journal_entry', 'fx_revaluation_run')",
    )

    # 9. Seed additive RBAC permissions for journals, FX policy/revaluation, and presentation translation
    _seed_mc02b_permissions()


def downgrade() -> None:
    _remove_mc02b_permissions()

    # Revert approval_decisions CHECK constraint
    op.drop_constraint(
        "ck_approval_decisions_target_type_valid",
        "approval_decisions",
        type_="check",
    )
    op.create_check_constraint(
        "ck_approval_decisions_target_type_valid",
        "approval_decisions",
        "target_type IN ('exception_resolution', 'ledger_adjustment', 'period_close')",
    )

    # Drop deferred balance triggers & journal immutability trigger
    op.execute("DROP TRIGGER IF EXISTS trg_journal_balance_on_le ON ledger_entries")
    op.execute("DROP TRIGGER IF EXISTS trg_journal_balance_on_je ON journal_entries")
    op.execute("DROP FUNCTION IF EXISTS cv_verify_journal_balance()")

    op.execute("DROP TRIGGER IF EXISTS trg_journal_entries_immutable ON journal_entries")
    op.execute("DROP FUNCTION IF EXISTS cv_enforce_journal_immutability()")

    # Restore Phase 1 cv_enforce_financial_immutability()
    op.execute(
        """
        CREATE OR REPLACE FUNCTION cv_enforce_financial_immutability()
        RETURNS trigger AS $$
        BEGIN
            IF TG_OP = 'DELETE' THEN
                RAISE EXCEPTION 'Financial % records cannot be deleted; post an explicit reversal instead', TG_TABLE_NAME;
            END IF;

            IF TG_TABLE_NAME = 'transactions' THEN
                IF OLD.status IN ('posted', 'reconciled', 'reversed') THEN
                    IF NEW.amount IS DISTINCT FROM OLD.amount
                       OR NEW.currency IS DISTINCT FROM OLD.currency
                       OR NEW.direction IS DISTINCT FROM OLD.direction
                       OR NEW.transaction_date IS DISTINCT FROM OLD.transaction_date
                       OR NEW.external_transaction_ref IS DISTINCT FROM OLD.external_transaction_ref
                       OR NEW.raw_payload_hash IS DISTINCT FROM OLD.raw_payload_hash
                       OR NEW.financial_account_id IS DISTINCT FROM OLD.financial_account_id THEN
                        RAISE EXCEPTION 'Immutable financial fields on posted/reconciled transaction % cannot be modified', OLD.id;
                    END IF;
                END IF;
            ELSIF TG_TABLE_NAME = 'ledger_entries' THEN
                IF OLD.status IN ('posted', 'reversed') THEN
                    IF NEW.debit_amount IS DISTINCT FROM OLD.debit_amount
                       OR NEW.credit_amount IS DISTINCT FROM OLD.credit_amount
                       OR NEW.currency IS DISTINCT FROM OLD.currency
                       OR NEW.entry_date IS DISTINCT FROM OLD.entry_date
                       OR NEW.gl_account_id IS DISTINCT FROM OLD.gl_account_id THEN
                        RAISE EXCEPTION 'Immutable financial fields on posted ledger_entry % cannot be modified', OLD.id;
                    END IF;
                END IF;
            END IF;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )

    # Drop ledger_entries additive indexes, constraints, FKs, and columns
    op.drop_index("ix_le_firm_journal", table_name="ledger_entries")
    op.drop_index("uq_le_journal_line", table_name="ledger_entries")
    for ck in (
        "ck_ledger_entries_line_number_positive",
        "ck_ledger_entries_oci_or_pnl_valid",
        "ck_ledger_entries_rate_type_valid",
        "ck_ledger_entries_conversion_direction_valid",
        "ck_ledger_entries_hist_rate_positive",
        "ck_ledger_entries_applied_rate_positive",
        "ck_ledger_entries_func_single_sided",
        "ck_ledger_entries_func_amounts_non_negative",
        "ck_ledger_entries_tx_amounts_non_negative",
        "ck_ledger_entries_func_currency_iso",
        "ck_ledger_entries_tx_currency_iso",
    ):
        op.drop_constraint(ck, "ledger_entries", type_="check")
    for fk in (
        "fk_le_fx_snapshot",
        "fk_le_historical_fx_rate",
        "fk_le_fx_rate",
        "fk_le_journal_entry",
    ):
        op.drop_constraint(fk, "ledger_entries", type_="foreignkey")
    for col in (
        "is_rounding_plug",
        "is_legacy_single_sided",
        "settlement_group_id",
        "is_monetary_line",
        "oci_or_pnl",
        "fx_snapshot_id",
        "historical_applied_rate",
        "historical_fx_rate_id",
        "rate_effective_at",
        "rate_type",
        "rate_source",
        "conversion_direction",
        "applied_rate",
        "fx_rate_id",
        "functional_credit_amount",
        "functional_debit_amount",
        "functional_currency",
        "transaction_credit_amount",
        "transaction_debit_amount",
        "transaction_currency",
        "line_number",
        "journal_entry_id",
    ):
        op.drop_column("ledger_entries", col)

    # Drop journal_entries
    _drop_tenant_rls("journal_entries")
    op.drop_index("ix_je_firm_status_kind", table_name="journal_entries")
    op.drop_index("ix_je_firm_client_period_date", table_name="journal_entries")
    op.drop_table("journal_entries")

    # Drop entity_fx_policies
    _drop_tenant_rls("entity_fx_policies")
    op.drop_index("uq_efxp_client_active", table_name="entity_fx_policies")
    op.drop_index("uq_efxp_firm_default_active", table_name="entity_fx_policies")
    op.drop_table("entity_fx_policies")

    # Drop chart_of_accounts additive constraints & columns
    for ck in (
        "ck_chart_of_accounts_revalue_requires_monetary",
        "ck_chart_of_accounts_fx_treatment_role_valid",
        "ck_chart_of_accounts_monetary_classification_valid",
    ):
        op.drop_constraint(ck, "chart_of_accounts", type_="check")
    for col in (
        "is_net_investment_item",
        "historical_rate_tracking",
        "fx_treatment_role",
        "fx_revalue_enabled",
        "monetary_classification",
    ):
        op.drop_column("chart_of_accounts", col)
