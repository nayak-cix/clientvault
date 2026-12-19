"""MC-01C Multi-currency FX infrastructure: immutable fx_rates and fx_translation_snapshots.

Revision ID: 20261218_0011
Revises: 20261218_0010
Create Date: 2026-12-18 16:15:00+00:00
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20261218_0011"
down_revision = "20261218_0010"
branch_labels = None
depends_on = None

_TENANT_POLICY_EXPR = "firm_id = NULLIF(current_setting('app.current_firm_id', true), '')::uuid"


def _apply_immutable_tenant_rls(table_name: str) -> None:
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
    op.execute(f"GRANT SELECT, INSERT ON {table_name} TO clientvault_app")


def _drop_tenant_rls(table_name: str) -> None:
    op.execute(f"REVOKE ALL ON {table_name} FROM clientvault_app")
    op.execute(f"DROP POLICY IF EXISTS {table_name}_tenant_isolation ON {table_name}")


def upgrade() -> None:
    op.create_table(
        "fx_rates",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("firm_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("from_currency", sa.String(length=3), nullable=False),
        sa.Column("to_currency", sa.String(length=3), nullable=False),
        sa.Column("exchange_rate", sa.Numeric(precision=24, scale=8), nullable=False),
        sa.Column("rate_source", sa.String(length=64), nullable=False),
        sa.Column("rate_type", sa.String(length=32), nullable=False),
        sa.Column("effective_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_by_membership_id", postgresql.UUID(as_uuid=True), nullable=False
        ),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_fx_rates"),
        sa.UniqueConstraint("firm_id", "id", name="uq_fxr_firm_id"),
        sa.UniqueConstraint(
            "firm_id",
            "from_currency",
            "to_currency",
            "rate_source",
            "rate_type",
            "effective_at",
            name="uq_fxr_firm_pair_source_type_effective",
        ),
        sa.ForeignKeyConstraint(
            ["firm_id"], ["firms.id"], ondelete="RESTRICT", name="fk_fxr_firm"
        ),
        sa.ForeignKeyConstraint(
            ["firm_id", "created_by_membership_id"],
            ["firm_memberships.firm_id", "firm_memberships.id"],
            ondelete="RESTRICT",
            name="fk_fxr_creator",
        ),
        sa.CheckConstraint(
            "from_currency ~ '^[A-Z]{3}$'", name="ck_fx_rates_from_currency_iso"
        ),
        sa.CheckConstraint(
            "to_currency ~ '^[A-Z]{3}$'", name="ck_fx_rates_to_currency_iso"
        ),
        sa.CheckConstraint(
            "from_currency <> to_currency", name="ck_fx_rates_distinct_currencies"
        ),
        sa.CheckConstraint(
            "exchange_rate > 0", name="ck_fx_rates_exchange_rate_positive"
        ),
        sa.CheckConstraint(
            "char_length(trim(rate_source)) > 0", name="ck_fx_rates_rate_source_present"
        ),
        sa.CheckConstraint(
            "rate_type IN ('spot', 'closing', 'average', 'fixed_contract')",
            name="ck_fx_rates_rate_type_valid",
        ),
    )
    op.create_index(
        "ix_fxr_firm_pair_lookup",
        "fx_rates",
        [
            "firm_id",
            "from_currency",
            "to_currency",
            "rate_source",
            "rate_type",
            "effective_at",
        ],
    )

    op.create_table(
        "fx_translation_snapshots",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("firm_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("client_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("source_object_type", sa.String(length=40), nullable=False),
        sa.Column("source_object_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "original_amount", sa.Numeric(precision=18, scale=4), nullable=False
        ),
        sa.Column("original_currency", sa.String(length=3), nullable=False),
        sa.Column("target_currency", sa.String(length=3), nullable=False),
        sa.Column("target_scope", sa.String(length=32), nullable=False),
        sa.Column("fx_rate_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("applied_rate", sa.Numeric(precision=24, scale=12), nullable=False),
        sa.Column("conversion_direction", sa.String(length=16), nullable=False),
        sa.Column("rate_source", sa.String(length=64), nullable=False),
        sa.Column("rate_type", sa.String(length=32), nullable=False),
        sa.Column("rate_effective_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "converted_amount", sa.Numeric(precision=18, scale=4), nullable=False
        ),
        sa.Column("conversion_purpose", sa.String(length=64), nullable=False),
        sa.Column(
            "is_revaluation",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column(
            "supersedes_snapshot_id", postgresql.UUID(as_uuid=True), nullable=True
        ),
        sa.Column(
            "created_by_membership_id", postgresql.UUID(as_uuid=True), nullable=False
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_fx_translation_snapshots"),
        sa.UniqueConstraint("firm_id", "id", name="uq_fxsnap_firm_id"),
        sa.ForeignKeyConstraint(
            ["firm_id"], ["firms.id"], ondelete="RESTRICT", name="fk_fxsnap_firm"
        ),
        sa.ForeignKeyConstraint(
            ["firm_id", "client_id"],
            ["clients.firm_id", "clients.id"],
            ondelete="RESTRICT",
            name="fk_fxsnap_client",
        ),
        sa.ForeignKeyConstraint(
            ["firm_id", "fx_rate_id"],
            ["fx_rates.firm_id", "fx_rates.id"],
            ondelete="RESTRICT",
            name="fk_fxsnap_rate",
        ),
        sa.ForeignKeyConstraint(
            ["firm_id", "supersedes_snapshot_id"],
            ["fx_translation_snapshots.firm_id", "fx_translation_snapshots.id"],
            ondelete="RESTRICT",
            name="fk_fxsnap_supersedes",
        ),
        sa.ForeignKeyConstraint(
            ["firm_id", "created_by_membership_id"],
            ["firm_memberships.firm_id", "firm_memberships.id"],
            ondelete="RESTRICT",
            name="fk_fxsnap_creator",
        ),
        sa.CheckConstraint(
            "source_object_type IN ('transaction', 'exception', 'reconciliation_run', 'accounting_period', 'financial_amount')",
            name="ck_fx_translation_snapshots_source_object_type_valid",
        ),
        sa.CheckConstraint(
            "original_currency ~ '^[A-Z]{3}$'",
            name="ck_fx_translation_snapshots_original_currency_iso",
        ),
        sa.CheckConstraint(
            "target_currency ~ '^[A-Z]{3}$'",
            name="ck_fx_translation_snapshots_target_currency_iso",
        ),
        sa.CheckConstraint(
            "original_currency <> target_currency",
            name="ck_fx_translation_snapshots_distinct_currencies",
        ),
        sa.CheckConstraint(
            "target_scope IN ('client_functional', 'firm_reporting', 'ad_hoc')",
            name="ck_fx_translation_snapshots_target_scope_valid",
        ),
        sa.CheckConstraint(
            "applied_rate > 0",
            name="ck_fx_translation_snapshots_applied_rate_positive",
        ),
        sa.CheckConstraint(
            "conversion_direction IN ('direct', 'inverse')",
            name="ck_fx_translation_snapshots_conversion_direction_valid",
        ),
        sa.CheckConstraint(
            "rate_type IN ('spot', 'closing', 'average', 'fixed_contract')",
            name="ck_fx_translation_snapshots_rate_type_valid",
        ),
        sa.CheckConstraint(
            "char_length(trim(rate_source)) > 0",
            name="ck_fx_translation_snapshots_rate_source_present",
        ),
        sa.CheckConstraint(
            "char_length(trim(conversion_purpose)) > 0",
            name="ck_fx_translation_snapshots_conversion_purpose_present",
        ),
    )
    op.create_index(
        "ix_fxsnap_firm_source",
        "fx_translation_snapshots",
        ["firm_id", "source_object_type", "source_object_id", "created_at"],
    )
    op.create_index(
        "ix_fxsnap_firm_client",
        "fx_translation_snapshots",
        ["firm_id", "client_id", "created_at"],
    )

    _apply_immutable_tenant_rls("fx_rates")
    _apply_immutable_tenant_rls("fx_translation_snapshots")

    op.execute(
        """
        CREATE TRIGGER trg_fx_rates_immutable
        BEFORE UPDATE OR DELETE ON fx_rates
        FOR EACH ROW
        EXECUTE FUNCTION cv_p5_immutable_provenance()
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_fx_translation_snapshots_immutable
        BEFORE UPDATE OR DELETE ON fx_translation_snapshots
        FOR EACH ROW
        EXECUTE FUNCTION cv_p5_immutable_provenance()
        """
    )


def downgrade() -> None:
    op.execute(
        "DROP TRIGGER IF EXISTS trg_fx_translation_snapshots_immutable ON fx_translation_snapshots"
    )
    op.execute("DROP TRIGGER IF EXISTS trg_fx_rates_immutable ON fx_rates")

    _drop_tenant_rls("fx_translation_snapshots")
    _drop_tenant_rls("fx_rates")

    op.drop_index("ix_fxsnap_firm_client", table_name="fx_translation_snapshots")
    op.drop_index("ix_fxsnap_firm_source", table_name="fx_translation_snapshots")
    op.drop_table("fx_translation_snapshots")

    op.drop_index("ix_fxr_firm_pair_lookup", table_name="fx_rates")
    op.drop_table("fx_rates")
