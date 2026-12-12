"""Phase 1 initial multi-tenant financial operations schema.

Revision ID: 20261209_0001
Revises: None
Create Date: 2026-12-09 20:50:00+00:00
"""
from __future__ import annotations

from typing import Sequence, Union
import uuid

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "20261209_0001"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TENANT_TABLES = [
    "firm_memberships",
    "clients",
    "accounting_periods",
    "close_checklist_items",
    "chart_of_accounts",
    "financial_accounts",
    "transactions",
    "ledger_entries",
    "reconciliation_runs",
    "reconciliation_matches",
    "exceptions",
    "investigation_records",
    "documents",
    "evidence_links",
    "approval_decisions",
    "comments",
    "assignments",
    "background_jobs",
    "retention_policies",
    "deletion_records",
]


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS pgcrypto")

    # 1. Firms (Tenants)
    op.create_table(
        "firms",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("firm_code", sa.String(length=64), nullable=False),
        sa.Column("legal_name", sa.String(length=255), nullable=False),
        sa.Column("base_currency", sa.String(length=3), nullable=False),
        sa.Column("timezone", sa.String(length=64), nullable=False, server_default=sa.text("'UTC'")),
        sa.Column("status", sa.String(length=32), nullable=False, server_default=sa.text("'active'")),
        sa.Column("deployment_mode", sa.String(length=32), nullable=False, server_default=sa.text("'local_docker'")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("timezone('UTC', now())"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("timezone('UTC', now())"), nullable=False),
        sa.CheckConstraint("base_currency ~ '^[A-Z]{3}$'", name="ck_firms_base_currency_iso4217"),
        sa.CheckConstraint("status IN ('active', 'suspended', 'offboarding', 'archived')", name="ck_firms_status_valid"),
        sa.CheckConstraint("deployment_mode IN ('local_docker', 'dedicated_vpc', 'managed_cloud')", name="ck_firms_deployment_mode_valid"),
        sa.PrimaryKeyConstraint("id", name="pk_firms"),
        sa.UniqueConstraint("firm_code", name="uq_firms_firm_code"),
    )

    # 2. Users
    op.create_table(
        "users",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("full_name", sa.String(length=255), nullable=False),
        sa.Column("password_hash", sa.Text(), nullable=False),
        sa.Column("password_algo", sa.String(length=32), nullable=False, server_default=sa.text("'argon2id'")),
        sa.Column("mfa_enabled", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("status", sa.String(length=32), nullable=False, server_default=sa.text("'active'")),
        sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("timezone('UTC', now())"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("timezone('UTC', now())"), nullable=False),
        sa.CheckConstraint("position('@' in email) > 1", name="ck_users_email_format"),
        sa.CheckConstraint("password_algo IN ('argon2id', 'argon2id-v2')", name="ck_users_password_algo_valid"),
        sa.CheckConstraint("status IN ('active', 'locked', 'disabled', 'pending_verification')", name="ck_users_status_valid"),
        sa.PrimaryKeyConstraint("id", name="pk_users"),
        sa.UniqueConstraint("email", name="uq_users_email"),
    )

    # 3. Roles & Permissions
    op.create_table(
        "roles",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("firm_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("code", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("is_system", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("timezone('UTC', now())"), nullable=False),
        sa.ForeignKeyConstraint(["firm_id"], ["firms.id"], name="fk_roles_firm_id_firms", ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name="pk_roles"),
    )
    op.create_index("uq_roles_system_code", "roles", ["code"], unique=True, postgresql_where=sa.text("firm_id IS NULL"))
    op.create_index("uq_roles_firm_code", "roles", ["firm_id", "code"], unique=True, postgresql_where=sa.text("firm_id IS NOT NULL"))

    op.create_table(
        "permissions",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("code", sa.String(length=100), nullable=False),
        sa.Column("domain", sa.String(length=64), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_permissions"),
        sa.UniqueConstraint("code", name="uq_permissions_code"),
    )

    op.create_table(
        "role_permissions",
        sa.Column("role_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("permission_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.ForeignKeyConstraint(["permission_id"], ["permissions.id"], name="fk_role_permissions_permission_id_permissions", ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["role_id"], ["roles.id"], name="fk_role_permissions_role_id_roles", ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("role_id", "permission_id", name="pk_role_permissions"),
    )

    # 4. Firm Memberships
    op.create_table(
        "firm_memberships",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("firm_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("role_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default=sa.text("'active'")),
        sa.Column("invited_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("joined_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("timezone('UTC', now())"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("timezone('UTC', now())"), nullable=False),
        sa.CheckConstraint("status IN ('invited', 'active', 'suspended', 'revoked')", name="ck_firm_memberships_status_valid"),
        sa.ForeignKeyConstraint(["firm_id"], ["firms.id"], name="fk_firm_memberships_firm_id_firms", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["invited_by_user_id"], ["users.id"], name="fk_firm_memberships_invited_by_user_id_users", ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["role_id"], ["roles.id"], name="fk_firm_memberships_role_id_roles", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name="fk_firm_memberships_user_id_users", ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name="pk_firm_memberships"),
        sa.UniqueConstraint("firm_id", "id", name="uq_firm_memberships_firm_id_id"),
        sa.UniqueConstraint("firm_id", "user_id", name="uq_firm_memberships_firm_id_user_id"),
    )
    op.create_index("ix_firm_memberships_firm_status", "firm_memberships", ["firm_id", "status"])

    # 5. Clients / Legal Entities
    op.create_table(
        "clients",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("firm_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("client_code", sa.String(length=64), nullable=False),
        sa.Column("legal_name", sa.String(length=255), nullable=False),
        sa.Column("sector", sa.String(length=120), nullable=True),
        sa.Column("registration_ref", sa.String(length=120), nullable=True),
        sa.Column("functional_currency", sa.String(length=3), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default=sa.text("'active'")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("timezone('UTC', now())"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("timezone('UTC', now())"), nullable=False),
        sa.CheckConstraint("functional_currency ~ '^[A-Z]{3}$'", name="ck_clients_functional_currency_iso4217"),
        sa.CheckConstraint("status IN ('active', 'onboarding', 'inactive', 'archived')", name="ck_clients_status_valid"),
        sa.ForeignKeyConstraint(["firm_id"], ["firms.id"], name="fk_clients_firm_id_firms", ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name="pk_clients"),
        sa.UniqueConstraint("firm_id", "client_code", name="uq_clients_firm_id_client_code"),
        sa.UniqueConstraint("firm_id", "id", name="uq_clients_firm_id_id"),
    )
    op.create_index("ix_clients_firm_status", "clients", ["firm_id", "status"])

    # 6. Accounting Periods & Close Checklist
    op.create_table(
        "accounting_periods",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("firm_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("client_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("period_code", sa.String(length=32), nullable=False),
        sa.Column("period_name", sa.String(length=64), nullable=False),
        sa.Column("start_date", sa.Date(), nullable=False),
        sa.Column("end_date", sa.Date(), nullable=False),
        sa.Column("close_status", sa.String(length=32), nullable=False, server_default=sa.text("'open'")),
        sa.Column("close_progress_pct", sa.Numeric(precision=5, scale=2), nullable=False, server_default=sa.text("0.00")),
        sa.Column("closed_by_membership_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reopened_reason", sa.Text(), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("timezone('UTC', now())"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("timezone('UTC', now())"), nullable=False),
        sa.CheckConstraint("end_date >= start_date", name="ck_accounting_periods_date_range_valid"),
        sa.CheckConstraint("close_status IN ('open', 'in_progress', 'in_review', 'closed', 'reopened')", name="ck_accounting_periods_close_status_valid"),
        sa.CheckConstraint("close_progress_pct >= 0 AND close_progress_pct <= 100", name="ck_accounting_periods_close_progress_range"),
        sa.ForeignKeyConstraint(["firm_id", "client_id"], ["clients.firm_id", "clients.id"], name="fk_periods_firm_client", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["firm_id", "closed_by_membership_id"], ["firm_memberships.firm_id", "firm_memberships.id"], name="fk_periods_closed_by", ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name="pk_accounting_periods"),
        sa.UniqueConstraint("firm_id", "client_id", "period_code", name="uq_accounting_periods_firm_client_period"),
        sa.UniqueConstraint("firm_id", "id", name="uq_accounting_periods_firm_id_id"),
    )
    op.create_index("ix_periods_firm_client_status", "accounting_periods", ["firm_id", "client_id", "close_status"])

    op.create_table(
        "close_checklist_items",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("firm_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("period_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("client_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("category", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default=sa.text("'pending'")),
        sa.Column("is_blocker", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("owner_membership_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("timezone('UTC', now())"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("timezone('UTC', now())"), nullable=False),
        sa.CheckConstraint("status IN ('pending', 'in_progress', 'blocked', 'completed', 'waived')", name="ck_close_checklist_items_status_valid"),
        sa.ForeignKeyConstraint(["firm_id", "client_id"], ["clients.firm_id", "clients.id"], name="fk_checklist_client", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["firm_id", "owner_membership_id"], ["firm_memberships.firm_id", "firm_memberships.id"], name="fk_checklist_owner", ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["firm_id", "period_id"], ["accounting_periods.firm_id", "accounting_periods.id"], name="fk_checklist_period", ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name="pk_close_checklist_items"),
    )
    op.create_index("ix_checklist_firm_period", "close_checklist_items", ["firm_id", "period_id", "status"])

    # 7. Chart of Accounts & Financial Accounts
    op.create_table(
        "chart_of_accounts",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("firm_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("client_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("account_code", sa.String(length=40), nullable=False),
        sa.Column("account_name", sa.String(length=255), nullable=False),
        sa.Column("account_type", sa.String(length=32), nullable=False),
        sa.Column("normal_balance", sa.String(length=16), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("parent_account_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("timezone('UTC', now())"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("timezone('UTC', now())"), nullable=False),
        sa.CheckConstraint("account_type IN ('asset', 'liability', 'equity', 'revenue', 'expense')", name="ck_chart_of_accounts_account_type_valid"),
        sa.CheckConstraint("normal_balance IN ('debit', 'credit')", name="ck_chart_of_accounts_normal_balance_valid"),
        sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name="ck_chart_of_accounts_currency_iso4217"),
        sa.ForeignKeyConstraint(["firm_id", "client_id"], ["clients.firm_id", "clients.id"], name="fk_coa_client", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["firm_id", "parent_account_id"], ["chart_of_accounts.firm_id", "chart_of_accounts.id"], name="fk_coa_parent", ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name="pk_chart_of_accounts"),
        sa.UniqueConstraint("firm_id", "client_id", "account_code", name="uq_chart_of_accounts_firm_client_account_code"),
        sa.UniqueConstraint("firm_id", "id", name="uq_chart_of_accounts_firm_id_id"),
    )
    op.create_index("ix_coa_firm_client", "chart_of_accounts", ["firm_id", "client_id"])

    op.create_table(
        "financial_accounts",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("firm_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("client_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("gl_account_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("account_name", sa.String(length=255), nullable=False),
        sa.Column("account_kind", sa.String(length=32), nullable=False),
        sa.Column("institution_name", sa.String(length=160), nullable=True),
        sa.Column("account_mask", sa.String(length=32), nullable=True),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default=sa.text("'active'")),
        sa.Column("last_reconciled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("timezone('UTC', now())"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("timezone('UTC', now())"), nullable=False),
        sa.CheckConstraint("account_kind IN ('bank', 'credit_card', 'payment_gateway', 'ap_subledger', 'ar_subledger', 'payroll', 'clearing')", name="ck_financial_accounts_account_kind_valid"),
        sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name="ck_financial_accounts_currency_iso4217"),
        sa.CheckConstraint("status IN ('active', 'inactive', 'closed')", name="ck_financial_accounts_status_valid"),
        sa.ForeignKeyConstraint(["firm_id", "client_id"], ["clients.firm_id", "clients.id"], name="fk_fin_acc_client", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["firm_id", "gl_account_id"], ["chart_of_accounts.firm_id", "chart_of_accounts.id"], name="fk_fin_acc_gl", ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name="pk_financial_accounts"),
        sa.UniqueConstraint("firm_id", "id", name="uq_financial_accounts_firm_id_id"),
    )
    op.create_index("ix_fin_acc_firm_client", "financial_accounts", ["firm_id", "client_id"])

    # 8. Transactions & Ledger Entries
    op.create_table(
        "transactions",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("firm_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("client_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("period_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("financial_account_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source_system", sa.String(length=64), nullable=False),
        sa.Column("external_transaction_ref", sa.String(length=160), nullable=False),
        sa.Column("idempotency_key", sa.String(length=160), nullable=False),
        sa.Column("transaction_date", sa.Date(), nullable=False),
        sa.Column("posted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("direction", sa.String(length=16), nullable=False),
        sa.Column("amount", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("counterparty_name", sa.String(length=255), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False, server_default=sa.text("'imported'")),
        sa.Column("reverses_transaction_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("raw_payload_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("timezone('UTC', now())"), nullable=False),
        sa.CheckConstraint("source_system IN ('bank_statement', 'general_ledger', 'ap_invoice', 'settlement_report', 'payroll', 'manual_upload')", name="ck_transactions_source_system_valid"),
        sa.CheckConstraint("direction IN ('debit', 'credit')", name="ck_transactions_direction_valid"),
        sa.CheckConstraint("amount > 0", name="ck_transactions_amount_positive"),
        sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name="ck_transactions_currency_iso4217"),
        sa.CheckConstraint("status IN ('imported', 'posted', 'reconciled', 'reversed', 'voided')", name="ck_transactions_status_valid"),
        sa.CheckConstraint("raw_payload_hash ~ '^[0-9a-f]{64}$'", name="ck_transactions_raw_payload_hash_sha256"),
        sa.ForeignKeyConstraint(["firm_id", "client_id"], ["clients.firm_id", "clients.id"], name="fk_tx_client", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["firm_id", "financial_account_id"], ["financial_accounts.firm_id", "financial_accounts.id"], name="fk_tx_fin_acc", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["firm_id", "period_id"], ["accounting_periods.firm_id", "accounting_periods.id"], name="fk_tx_period", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["firm_id", "reverses_transaction_id"], ["transactions.firm_id", "transactions.id"], name="fk_tx_reverses", ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name="pk_transactions"),
        sa.UniqueConstraint("firm_id", "financial_account_id", "external_transaction_ref", name="uq_transactions_firm_acc_ext_ref"),
        sa.UniqueConstraint("firm_id", "id", name="uq_transactions_firm_id_id"),
        sa.UniqueConstraint("firm_id", "idempotency_key", name="uq_transactions_firm_idempotency_key"),
    )
    op.create_index("ix_tx_firm_period_account", "transactions", ["firm_id", "period_id", "financial_account_id", "transaction_date"])

    op.create_table(
        "ledger_entries",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("firm_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("client_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("period_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("gl_account_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("transaction_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("journal_batch_ref", sa.String(length=120), nullable=False),
        sa.Column("entry_date", sa.Date(), nullable=False),
        sa.Column("debit_amount", sa.Numeric(precision=18, scale=4), nullable=False, server_default=sa.text("0.0000")),
        sa.Column("credit_amount", sa.Numeric(precision=18, scale=4), nullable=False, server_default=sa.text("0.0000")),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default=sa.text("'draft'")),
        sa.Column("reverses_entry_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("approved_by_membership_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("timezone('UTC', now())"), nullable=False),
        sa.CheckConstraint("debit_amount >= 0", name="ck_ledger_entries_debit_non_negative"),
        sa.CheckConstraint("credit_amount >= 0", name="ck_ledger_entries_credit_non_negative"),
        sa.CheckConstraint("(debit_amount > 0 AND credit_amount = 0) OR (credit_amount > 0 AND debit_amount = 0)", name="ck_ledger_entries_single_sided_posting"),
        sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name="ck_ledger_entries_currency_iso4217"),
        sa.CheckConstraint("status IN ('draft', 'posted', 'reversed')", name="ck_ledger_entries_status_valid"),
        sa.ForeignKeyConstraint(["firm_id", "approved_by_membership_id"], ["firm_memberships.firm_id", "firm_memberships.id"], name="fk_le_approved_by", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["firm_id", "client_id"], ["clients.firm_id", "clients.id"], name="fk_le_client", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["firm_id", "gl_account_id"], ["chart_of_accounts.firm_id", "chart_of_accounts.id"], name="fk_le_coa", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["firm_id", "period_id"], ["accounting_periods.firm_id", "accounting_periods.id"], name="fk_le_period", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["firm_id", "reverses_entry_id"], ["ledger_entries.firm_id", "ledger_entries.id"], name="fk_le_reverses", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["firm_id", "transaction_id"], ["transactions.firm_id", "transactions.id"], name="fk_le_tx", ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name="pk_ledger_entries"),
        sa.UniqueConstraint("firm_id", "id", name="uq_ledger_entries_firm_id_id"),
    )
    op.create_index("ix_le_firm_period_gl", "ledger_entries", ["firm_id", "period_id", "gl_account_id", "entry_date"])

    # 9. Reconciliation Runs & Matches
    op.create_table(
        "reconciliation_runs",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("firm_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("client_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("period_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("financial_account_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("idempotency_key", sa.String(length=160), nullable=False),
        sa.Column("run_status", sa.String(length=32), nullable=False, server_default=sa.text("'queued'")),
        sa.Column("initiated_by_membership_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("total_source_amount", sa.Numeric(precision=18, scale=4), nullable=False, server_default=sa.text("0.0000")),
        sa.Column("total_ledger_amount", sa.Numeric(precision=18, scale=4), nullable=False, server_default=sa.text("0.0000")),
        sa.Column("net_variance_amount", sa.Numeric(precision=18, scale=4), nullable=False, server_default=sa.text("0.0000")),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("timezone('UTC', now())"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("timezone('UTC', now())"), nullable=False),
        sa.CheckConstraint("run_status IN ('queued', 'running', 'completed', 'failed')", name="ck_reconciliation_runs_run_status_valid"),
        sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name="ck_reconciliation_runs_currency_iso4217"),
        sa.ForeignKeyConstraint(["firm_id", "client_id"], ["clients.firm_id", "clients.id"], name="fk_recon_run_client", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["firm_id", "financial_account_id"], ["financial_accounts.firm_id", "financial_accounts.id"], name="fk_recon_run_acc", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["firm_id", "initiated_by_membership_id"], ["firm_memberships.firm_id", "firm_memberships.id"], name="fk_recon_run_actor", ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["firm_id", "period_id"], ["accounting_periods.firm_id", "accounting_periods.id"], name="fk_recon_run_period", ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name="pk_reconciliation_runs"),
        sa.UniqueConstraint("firm_id", "id", name="uq_reconciliation_runs_firm_id_id"),
        sa.UniqueConstraint("firm_id", "idempotency_key", name="uq_reconciliation_runs_firm_idempotency_key"),
    )
    op.create_index("ix_recon_runs_firm_period_acc", "reconciliation_runs", ["firm_id", "period_id", "financial_account_id"])

    op.create_table(
        "reconciliation_matches",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("firm_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("reconciliation_run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("client_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("period_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source_transaction_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("ledger_entry_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("match_status", sa.String(length=32), nullable=False),
        sa.Column("matched_amount", sa.Numeric(precision=18, scale=4), nullable=False, server_default=sa.text("0.0000")),
        sa.Column("variance_amount", sa.Numeric(precision=18, scale=4), nullable=False, server_default=sa.text("0.0000")),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("matching_rationale", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("timezone('UTC', now())"), nullable=False),
        sa.CheckConstraint("source_transaction_id IS NOT NULL OR ledger_entry_id IS NOT NULL", name="ck_reconciliation_matches_at_least_one_side"),
        sa.CheckConstraint("match_status IN ('matched', 'unmatched', 'partially_matched')", name="ck_reconciliation_matches_match_status_valid"),
        sa.CheckConstraint("matched_amount >= 0", name="ck_reconciliation_matches_matched_amount_non_negative"),
        sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name="ck_reconciliation_matches_currency_iso4217"),
        sa.ForeignKeyConstraint(["firm_id", "client_id"], ["clients.firm_id", "clients.id"], name="fk_recon_match_client", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["firm_id", "ledger_entry_id"], ["ledger_entries.firm_id", "ledger_entries.id"], name="fk_recon_match_le", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["firm_id", "period_id"], ["accounting_periods.firm_id", "accounting_periods.id"], name="fk_recon_match_period", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["firm_id", "reconciliation_run_id"], ["reconciliation_runs.firm_id", "reconciliation_runs.id"], name="fk_recon_match_run", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["firm_id", "source_transaction_id"], ["transactions.firm_id", "transactions.id"], name="fk_recon_match_tx", ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name="pk_reconciliation_matches"),
        sa.UniqueConstraint("firm_id", "id", name="uq_reconciliation_matches_firm_id_id"),
    )
    op.create_index("ix_recon_matches_firm_run_status", "reconciliation_matches", ["firm_id", "reconciliation_run_id", "match_status"])

    # 10. Exceptions
    op.create_table(
        "exceptions",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("firm_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("client_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("period_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("financial_account_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("reconciliation_match_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("transaction_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("exception_ref", sa.String(length=40), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("flagged_reason", sa.Text(), nullable=False),
        sa.Column("required_action", sa.Text(), nullable=False),
        sa.Column("classification", sa.String(length=32), nullable=False, server_default=sa.text("'system_anomaly'")),
        sa.Column("severity", sa.String(length=16), nullable=False),
        sa.Column("materiality", sa.String(length=16), nullable=False, server_default=sa.text("'standard'")),
        sa.Column("impact_amount", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default=sa.text("'open'")),
        sa.Column("assignee_membership_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("ageing_started_at", sa.DateTime(timezone=True), server_default=sa.text("timezone('UTC', now())"), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("timezone('UTC', now())"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("timezone('UTC', now())"), nullable=False),
        sa.CheckConstraint("classification IN ('system_anomaly', 'confirmed_error', 'false_positive')", name="ck_exceptions_classification_valid"),
        sa.CheckConstraint("severity IN ('low', 'medium', 'high', 'critical')", name="ck_exceptions_severity_valid"),
        sa.CheckConstraint("materiality IN ('standard', 'material')", name="ck_exceptions_materiality_valid"),
        sa.CheckConstraint("impact_amount >= 0", name="ck_exceptions_impact_non_negative"),
        sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name="ck_exceptions_currency_iso4217"),
        sa.CheckConstraint("status IN ('open', 'evidence_requested', 'reviewed', 'approved', 'escalated', 'resolved', 'dismissed')", name="ck_exceptions_status_valid"),
        sa.ForeignKeyConstraint(["firm_id", "assignee_membership_id"], ["firm_memberships.firm_id", "firm_memberships.id"], name="fk_exc_assignee", ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["firm_id", "client_id"], ["clients.firm_id", "clients.id"], name="fk_exc_client", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["firm_id", "financial_account_id"], ["financial_accounts.firm_id", "financial_accounts.id"], name="fk_exc_fin_acc", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["firm_id", "period_id"], ["accounting_periods.firm_id", "accounting_periods.id"], name="fk_exc_period", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["firm_id", "reconciliation_match_id"], ["reconciliation_matches.firm_id", "reconciliation_matches.id"], name="fk_exc_recon_match", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["firm_id", "transaction_id"], ["transactions.firm_id", "transactions.id"], name="fk_exc_tx", ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name="pk_exceptions"),
        sa.UniqueConstraint("firm_id", "exception_ref", name="uq_exceptions_firm_exception_ref"),
        sa.UniqueConstraint("firm_id", "id", name="uq_exceptions_firm_id_id"),
    )
    op.create_index("ix_exceptions_firm_status_sev", "exceptions", ["firm_id", "status", "severity", "ageing_started_at"])
    op.create_index("ix_exceptions_firm_client_period", "exceptions", ["firm_id", "client_id", "period_id"])

    # 11. Investigation Records
    op.create_table(
        "investigation_records",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("firm_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("exception_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source_provenance", sa.String(length=64), nullable=False),
        sa.Column("untrusted_input_isolated", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("is_ai_advisory", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("ai_summary", sa.Text(), nullable=True),
        sa.Column("ai_rationale", sa.Text(), nullable=True),
        sa.Column("ai_confidence", sa.String(length=16), nullable=True),
        sa.Column("ai_confidence_basis", sa.Text(), nullable=True),
        sa.Column("human_findings", sa.Text(), nullable=True),
        sa.Column("investigated_by_membership_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("investigated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("timezone('UTC', now())"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("timezone('UTC', now())"), nullable=False),
        sa.CheckConstraint("untrusted_input_isolated = TRUE", name="ck_investigation_records_untrusted_input_isolated_required"),
        sa.CheckConstraint("is_ai_advisory = TRUE", name="ck_investigation_records_ai_strictly_advisory"),
        sa.CheckConstraint("ai_confidence IN ('low', 'medium', 'high') OR ai_confidence IS NULL", name="ck_investigation_records_ai_confidence_valid"),
        sa.ForeignKeyConstraint(["firm_id", "exception_id"], ["exceptions.firm_id", "exceptions.id"], name="fk_inv_exception", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["firm_id", "investigated_by_membership_id"], ["firm_memberships.firm_id", "firm_memberships.id"], name="fk_inv_actor", ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id", name="pk_investigation_records"),
        sa.UniqueConstraint("firm_id", "id", name="uq_investigation_records_firm_id_id"),
    )
    op.create_index("ix_inv_firm_exception", "investigation_records", ["firm_id", "exception_id"])

    # 18a. Retention Policies (referenced by documents)
    op.create_table(
        "retention_policies",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("firm_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("record_category", sa.String(length=64), nullable=False),
        sa.Column("retention_days", sa.Integer(), nullable=False),
        sa.Column("legal_framework", sa.String(length=64), nullable=False),
        sa.Column("auto_archive", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("timezone('UTC', now())"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("timezone('UTC', now())"), nullable=False),
        sa.CheckConstraint("record_category IN ('financial_ledger', 'reconciliation', 'exception_investigation', 'document_evidence', 'audit_log', 'pii_account')", name="ck_retention_policies_record_category_valid"),
        sa.CheckConstraint("retention_days >= 365 OR record_category = 'pii_account'", name="ck_retention_policies_statutory_minimum_days"),
        sa.CheckConstraint("legal_framework IN ('DPDP', 'GDPR', 'STATUTORY_TAX', 'FIRM_POLICY')", name="ck_retention_policies_legal_framework_valid"),
        sa.ForeignKeyConstraint(["firm_id"], ["firms.id"], name="fk_retention_policies_firm_id_firms", ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name="pk_retention_policies"),
        sa.UniqueConstraint("firm_id", "record_category", name="uq_retention_policies_firm_category"),
        sa.UniqueConstraint("firm_id", "id", name="uq_retention_policies_firm_id_id"),
    )

    # 12. Documents & Evidence Links
    op.create_table(
        "documents",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("firm_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("client_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("period_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("storage_backend", sa.String(length=32), nullable=False, server_default=sa.text("'configurable_fs'")),
        sa.Column("storage_key", sa.String(length=512), nullable=False),
        sa.Column("original_filename", sa.String(length=255), nullable=False),
        sa.Column("mime_type", sa.String(length=128), nullable=False),
        sa.Column("byte_size", sa.BigInteger(), nullable=False),
        sa.Column("sha256_digest", sa.String(length=64), nullable=False),
        sa.Column("encryption_key_id", sa.String(length=128), nullable=False),
        sa.Column("encryption_algo", sa.String(length=64), nullable=False, server_default=sa.text("'AES-256-GCM'")),
        sa.Column("uploaded_by_membership_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("retention_policy_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("legal_hold", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("timezone('UTC', now())"), nullable=False),
        sa.CheckConstraint("storage_backend IN ('configurable_fs', 's3_compatible', 'azure_blob', 'gcs')", name="ck_documents_storage_backend_valid"),
        sa.CheckConstraint("byte_size > 0", name="ck_documents_byte_size_positive"),
        sa.CheckConstraint("sha256_digest ~ '^[0-9a-f]{64}$'", name="ck_documents_sha256_hex_valid"),
        sa.ForeignKeyConstraint(["firm_id", "client_id"], ["clients.firm_id", "clients.id"], name="fk_doc_client", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["firm_id", "period_id"], ["accounting_periods.firm_id", "accounting_periods.id"], name="fk_doc_period", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["firm_id", "retention_policy_id"], ["retention_policies.firm_id", "retention_policies.id"], name="fk_doc_retention", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["firm_id", "uploaded_by_membership_id"], ["firm_memberships.firm_id", "firm_memberships.id"], name="fk_doc_uploader", ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name="pk_documents"),
        sa.UniqueConstraint("firm_id", "id", name="uq_documents_firm_id_id"),
        sa.UniqueConstraint("firm_id", "storage_key", name="uq_documents_firm_storage_key"),
    )
    op.create_index("ix_documents_firm_client", "documents", ["firm_id", "client_id", "period_id"])

    op.create_table(
        "evidence_links",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("firm_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("document_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("exception_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("reconciliation_match_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("investigation_record_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("linked_by_membership_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("timezone('UTC', now())"), nullable=False),
        sa.CheckConstraint("exception_id IS NOT NULL OR reconciliation_match_id IS NOT NULL OR investigation_record_id IS NOT NULL", name="ck_evidence_links_target_required"),
        sa.ForeignKeyConstraint(["firm_id", "document_id"], ["documents.firm_id", "documents.id"], name="fk_evlink_doc", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["firm_id", "exception_id"], ["exceptions.firm_id", "exceptions.id"], name="fk_evlink_exc", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["firm_id", "investigation_record_id"], ["investigation_records.firm_id", "investigation_records.id"], name="fk_evlink_inv", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["firm_id", "linked_by_membership_id"], ["firm_memberships.firm_id", "firm_memberships.id"], name="fk_evlink_actor", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["firm_id", "reconciliation_match_id"], ["reconciliation_matches.firm_id", "reconciliation_matches.id"], name="fk_evlink_recon", ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name="pk_evidence_links"),
    )
    op.create_index("ix_evlink_firm_doc", "evidence_links", ["firm_id", "document_id"])

    # 13. Approval Decisions
    op.create_table(
        "approval_decisions",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("firm_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("client_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("period_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("target_type", sa.String(length=32), nullable=False),
        sa.Column("exception_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("ledger_entry_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("requested_by_membership_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("decided_by_membership_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("decision_status", sa.String(length=32), nullable=False, server_default=sa.text("'pending'")),
        sa.Column("decision_rationale", sa.Text(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("timezone('UTC', now())"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("timezone('UTC', now())"), nullable=False),
        sa.CheckConstraint("target_type IN ('exception_resolution', 'ledger_adjustment', 'period_close')", name="ck_approval_decisions_target_type_valid"),
        sa.CheckConstraint("decision_status IN ('pending', 'approved', 'rejected', 'escalated')", name="ck_approval_decisions_decision_status_valid"),
        sa.CheckConstraint("decision_status = 'pending' OR (decided_by_membership_id IS NOT NULL AND decision_rationale IS NOT NULL AND length(trim(decision_rationale)) > 0)", name="ck_approval_decisions_decided_requires_actor_and_rationale"),
        sa.CheckConstraint("decided_by_membership_id IS NULL OR decided_by_membership_id <> requested_by_membership_id", name="ck_approval_decisions_separation_of_duties"),
        sa.ForeignKeyConstraint(["firm_id", "client_id"], ["clients.firm_id", "clients.id"], name="fk_appr_client", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["firm_id", "decided_by_membership_id"], ["firm_memberships.firm_id", "firm_memberships.id"], name="fk_appr_decider", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["firm_id", "exception_id"], ["exceptions.firm_id", "exceptions.id"], name="fk_appr_exc", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["firm_id", "ledger_entry_id"], ["ledger_entries.firm_id", "ledger_entries.id"], name="fk_appr_le", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["firm_id", "period_id"], ["accounting_periods.firm_id", "accounting_periods.id"], name="fk_appr_period", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["firm_id", "requested_by_membership_id"], ["firm_memberships.firm_id", "firm_memberships.id"], name="fk_appr_requester", ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name="pk_approval_decisions"),
    )
    op.create_index("ix_appr_firm_status", "approval_decisions", ["firm_id", "decision_status", "period_id"])

    # 14. Comments & Assignments
    op.create_table(
        "comments",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("firm_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("target_type", sa.String(length=32), nullable=False),
        sa.Column("target_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("author_membership_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("timezone('UTC', now())"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("timezone('UTC', now())"), nullable=False),
        sa.CheckConstraint("target_type IN ('exception', 'investigation', 'reconciliation', 'approval')", name="ck_comments_target_type_valid"),
        sa.CheckConstraint("length(trim(body)) > 0", name="ck_comments_body_non_empty"),
        sa.ForeignKeyConstraint(["firm_id", "author_membership_id"], ["firm_memberships.firm_id", "firm_memberships.id"], name="fk_comment_author", ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name="pk_comments"),
    )
    op.create_index("ix_comments_firm_target", "comments", ["firm_id", "target_type", "target_id"])

    op.create_table(
        "assignments",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("firm_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("exception_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("assigned_to_membership_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("assigned_by_membership_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("assigned_at", sa.DateTime(timezone=True), server_default=sa.text("timezone('UTC', now())"), nullable=False),
        sa.ForeignKeyConstraint(["firm_id", "assigned_by_membership_id"], ["firm_memberships.firm_id", "firm_memberships.id"], name="fk_assign_by", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["firm_id", "assigned_to_membership_id"], ["firm_memberships.firm_id", "firm_memberships.id"], name="fk_assign_to", ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["firm_id", "exception_id"], ["exceptions.firm_id", "exceptions.id"], name="fk_assign_exc", ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name="pk_assignments"),
    )
    op.create_index("ix_assignments_firm_exc", "assignments", ["firm_id", "exception_id", "assigned_at"])

    # 15. Audit Events
    op.create_table(
        "audit_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("firm_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("actor_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("actor_membership_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("actor_role", sa.String(length=64), nullable=False),
        sa.Column("action", sa.String(length=80), nullable=False),
        sa.Column("entity_type", sa.String(length=64), nullable=False),
        sa.Column("entity_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("previous_state_ref", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("new_state_ref", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("evidence_refs", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("correlation_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("request_id", sa.String(length=128), nullable=True),
        sa.Column("prev_event_hash", sa.String(length=64), nullable=True),
        sa.Column("event_hash", sa.String(length=64), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), server_default=sa.text("timezone('UTC', now())"), nullable=False),
        sa.CheckConstraint("event_hash ~ '^[0-9a-f]{64}$'", name="ck_audit_events_event_hash_sha256"),
        sa.CheckConstraint("prev_event_hash IS NULL OR prev_event_hash ~ '^[0-9a-f]{64}$'", name="ck_audit_events_prev_hash_sha256"),
        sa.ForeignKeyConstraint(["actor_user_id"], ["users.id"], name="fk_audit_events_actor_user_id_users", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["firm_id"], ["firms.id"], name="fk_audit_events_firm_id_firms", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["firm_id", "actor_membership_id"], ["firm_memberships.firm_id", "firm_memberships.id"], name="fk_audit_membership", ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name="pk_audit_events"),
    )
    op.create_index("ix_audit_firm_occurred", "audit_events", ["firm_id", "occurred_at"])
    op.create_index("ix_audit_firm_entity", "audit_events", ["firm_id", "entity_type", "entity_id"])

    # 16. Background Jobs
    op.create_table(
        "background_jobs",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("firm_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("job_type", sa.String(length=64), nullable=False),
        sa.Column("idempotency_key", sa.String(length=160), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default=sa.text("'queued'")),
        sa.Column("payload_metadata", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("max_attempts", sa.Integer(), nullable=False, server_default=sa.text("3")),
        sa.Column("locked_by", sa.String(length=128), nullable=True),
        sa.Column("locked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error_summary", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("timezone('UTC', now())"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("timezone('UTC', now())"), nullable=False),
        sa.CheckConstraint("status IN ('queued', 'running', 'succeeded', 'failed', 'dead_letter')", name="ck_background_jobs_status_valid"),
        sa.CheckConstraint("attempt_count >= 0", name="ck_background_jobs_attempt_non_negative"),
        sa.CheckConstraint("max_attempts >= 1", name="ck_background_jobs_max_attempts_positive"),
        sa.ForeignKeyConstraint(["firm_id"], ["firms.id"], name="fk_background_jobs_firm_id_firms", ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name="pk_background_jobs"),
        sa.UniqueConstraint("firm_id", "idempotency_key", name="uq_background_jobs_firm_idempotency_key"),
    )
    op.create_index("ix_jobs_firm_status", "background_jobs", ["firm_id", "status", "created_at"])

    # 17. System Configurations
    op.create_table(
        "system_configurations",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("firm_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("config_key", sa.String(length=128), nullable=False),
        sa.Column("config_value", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("is_secret", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("updated_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("timezone('UTC', now())"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("timezone('UTC', now())"), nullable=False),
        sa.CheckConstraint("is_secret = FALSE", name="ck_system_configurations_no_secrets_in_config_table"),
        sa.ForeignKeyConstraint(["firm_id"], ["firms.id"], name="fk_system_configurations_firm_id_firms", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["updated_by_user_id"], ["users.id"], name="fk_system_configurations_updated_by_user_id_users", ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id", name="pk_system_configurations"),
    )
    op.create_index("uq_sysconfig_global_key", "system_configurations", ["config_key"], unique=True, postgresql_where=sa.text("firm_id IS NULL"))
    op.create_index("uq_sysconfig_firm_key", "system_configurations", ["firm_id", "config_key"], unique=True, postgresql_where=sa.text("firm_id IS NOT NULL"))

    # 18b. Deletion Records
    op.create_table(
        "deletion_records",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("firm_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("retention_policy_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("subject_type", sa.String(length=64), nullable=False),
        sa.Column("subject_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("legal_basis", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default=sa.text("'requested'")),
        sa.Column("requested_by_membership_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("approved_by_membership_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("scheduled_for", sa.DateTime(timezone=True), nullable=True),
        sa.Column("executed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("timezone('UTC', now())"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("timezone('UTC', now())"), nullable=False),
        sa.CheckConstraint("status IN ('requested', 'approved', 'blocked_legal_hold', 'executed', 'rejected')", name="ck_deletion_records_status_valid"),
        sa.CheckConstraint("approved_by_membership_id IS NULL OR approved_by_membership_id <> requested_by_membership_id", name="ck_deletion_records_separation_of_duties"),
        sa.ForeignKeyConstraint(["firm_id", "approved_by_membership_id"], ["firm_memberships.firm_id", "firm_memberships.id"], name="fk_del_approver", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["firm_id", "requested_by_membership_id"], ["firm_memberships.firm_id", "firm_memberships.id"], name="fk_del_requester", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["firm_id", "retention_policy_id"], ["retention_policies.firm_id", "retention_policies.id"], name="fk_del_retention_policy", ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name="pk_deletion_records"),
    )
    op.create_index("ix_deletion_firm_status", "deletion_records", ["firm_id", "status"])

    # Seed baseline system RBAC roles and permissions (before enabling RLS)
    _seed_rbac()

    # Database-enforced immutability & state transition triggers
    op.execute(
        """
        CREATE OR REPLACE FUNCTION cv_prevent_audit_mutation()
        RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION 'audit_events are append-only and immutable';
        END;
        $$ LANGUAGE plpgsql;

        CREATE TRIGGER trg_audit_events_immutable
        BEFORE UPDATE OR DELETE ON audit_events
        FOR EACH ROW EXECUTE FUNCTION cv_prevent_audit_mutation();
        """
    )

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

        CREATE TRIGGER trg_transactions_immutable
        BEFORE UPDATE OR DELETE ON transactions
        FOR EACH ROW EXECUTE FUNCTION cv_enforce_financial_immutability();

        CREATE TRIGGER trg_ledger_entries_immutable
        BEFORE UPDATE OR DELETE ON ledger_entries
        FOR EACH ROW EXECUTE FUNCTION cv_enforce_financial_immutability();
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION cv_enforce_exception_transition()
        RETURNS trigger AS $$
        BEGIN
            IF NEW.status IS DISTINCT FROM OLD.status THEN
                IF OLD.status = 'open' AND NEW.status NOT IN ('evidence_requested', 'reviewed', 'escalated', 'dismissed') THEN
                    RAISE EXCEPTION 'Invalid exception status transition from % to %', OLD.status, NEW.status;
                ELSIF OLD.status = 'evidence_requested' AND NEW.status NOT IN ('open', 'reviewed', 'escalated', 'dismissed') THEN
                    RAISE EXCEPTION 'Invalid exception status transition from % to %', OLD.status, NEW.status;
                ELSIF OLD.status = 'reviewed' AND NEW.status NOT IN ('approved', 'escalated', 'evidence_requested', 'dismissed') THEN
                    RAISE EXCEPTION 'Invalid exception status transition from % to %', OLD.status, NEW.status;
                ELSIF OLD.status = 'escalated' AND NEW.status NOT IN ('reviewed', 'approved', 'resolved', 'dismissed') THEN
                    RAISE EXCEPTION 'Invalid exception status transition from % to %', OLD.status, NEW.status;
                ELSIF OLD.status = 'approved' AND NEW.status NOT IN ('resolved') THEN
                    RAISE EXCEPTION 'Approved exception % can only transition to resolved', OLD.id;
                ELSIF OLD.status IN ('resolved', 'dismissed') THEN
                    RAISE EXCEPTION 'Terminal exception status % cannot transition to %', OLD.status, NEW.status;
                END IF;
            END IF;
            NEW.version = OLD.version + 1;
            NEW.updated_at = timezone('UTC', now());
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;

        CREATE TRIGGER trg_exceptions_transition
        BEFORE UPDATE ON exceptions
        FOR EACH ROW EXECUTE FUNCTION cv_enforce_exception_transition();
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION cv_enforce_period_transition()
        RETURNS trigger AS $$
        BEGIN
            IF NEW.close_status IS DISTINCT FROM OLD.close_status THEN
                IF OLD.close_status = 'closed' AND NEW.close_status <> 'reopened' THEN
                    RAISE EXCEPTION 'Closed accounting period % must transition to reopened with reason', OLD.id;
                END IF;
                IF NEW.close_status = 'reopened' AND (NEW.reopened_reason IS NULL OR length(trim(NEW.reopened_reason)) = 0) THEN
                    RAISE EXCEPTION 'Reopening accounting period % requires a non-empty reopened_reason', OLD.id;
                END IF;
                IF NEW.close_status = 'closed' AND NEW.closed_by_membership_id IS NULL THEN
                    RAISE EXCEPTION 'Closing accounting period % requires closed_by_membership_id', OLD.id;
                END IF;
            END IF;
            NEW.version = OLD.version + 1;
            NEW.updated_at = timezone('UTC', now());
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;

        CREATE TRIGGER trg_periods_transition
        BEFORE UPDATE ON accounting_periods
        FOR EACH ROW EXECUTE FUNCTION cv_enforce_period_transition();
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION cv_enforce_document_legal_hold()
        RETURNS trigger AS $$
        BEGIN
            IF TG_OP = 'DELETE' THEN
                IF OLD.legal_hold THEN
                    RAISE EXCEPTION 'Document % is under legal_hold and cannot be deleted', OLD.id;
                END IF;
                RETURN OLD;
            END IF;
            IF OLD.legal_hold AND NEW.deleted_at IS NOT NULL THEN
                RAISE EXCEPTION 'Document % is under legal_hold and cannot be marked deleted', OLD.id;
            END IF;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;

        CREATE TRIGGER trg_documents_legal_hold
        BEFORE UPDATE OR DELETE ON documents
        FOR EACH ROW EXECUTE FUNCTION cv_enforce_document_legal_hold();
        """
    )

    # Row-Level Security (RLS) policies — deny-by-default unless app.current_firm_id is set
    op.execute("ALTER TABLE firms ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE firms FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY rls_firms_tenant_isolation ON firms
        FOR ALL
        USING (id = NULLIF(current_setting('app.current_firm_id', true), '')::uuid)
        WITH CHECK (id = NULLIF(current_setting('app.current_firm_id', true), '')::uuid);
        """
    )

    for table in TENANT_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"""
            CREATE POLICY rls_{table}_tenant_isolation ON {table}
            FOR ALL
            USING (firm_id = NULLIF(current_setting('app.current_firm_id', true), '')::uuid)
            WITH CHECK (firm_id = NULLIF(current_setting('app.current_firm_id', true), '')::uuid);
            """
        )

    # Audit events RLS: select and insert strictly within tenant, no update/delete policy
    op.execute("ALTER TABLE audit_events ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE audit_events FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY rls_audit_events_select ON audit_events
        FOR SELECT
        USING (firm_id = NULLIF(current_setting('app.current_firm_id', true), '')::uuid);

        CREATE POLICY rls_audit_events_insert ON audit_events
        FOR INSERT
        WITH CHECK (firm_id = NULLIF(current_setting('app.current_firm_id', true), '')::uuid);
        """
    )

    # Shared-or-tenant tables (roles, system_configurations): read system baseline (firm_id IS NULL) or own tenant
    for shared_table in ("roles", "system_configurations"):
        op.execute(f"ALTER TABLE {shared_table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {shared_table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"""
            CREATE POLICY rls_{shared_table}_read ON {shared_table}
            FOR SELECT
            USING (
                firm_id IS NULL
                OR firm_id = NULLIF(current_setting('app.current_firm_id', true), '')::uuid
            );

            CREATE POLICY rls_{shared_table}_write ON {shared_table}
            FOR INSERT
            WITH CHECK (
                firm_id IS NOT NULL
                AND firm_id = NULLIF(current_setting('app.current_firm_id', true), '')::uuid
            );

            CREATE POLICY rls_{shared_table}_update ON {shared_table}
            FOR UPDATE
            USING (
                firm_id IS NOT NULL
                AND firm_id = NULLIF(current_setting('app.current_firm_id', true), '')::uuid
            )
            WITH CHECK (
                firm_id IS NOT NULL
                AND firm_id = NULLIF(current_setting('app.current_firm_id', true), '')::uuid
            );

            CREATE POLICY rls_{shared_table}_delete ON {shared_table}
            FOR DELETE
            USING (
                firm_id IS NOT NULL
                AND firm_id = NULLIF(current_setting('app.current_firm_id', true), '')::uuid
            );
            """
        )

    # Least-privilege grants if runtime role clientvault_app exists
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'clientvault_app') THEN
                GRANT USAGE ON SCHEMA public TO clientvault_app;
                GRANT SELECT, INSERT, UPDATE ON ALL TABLES IN SCHEMA public TO clientvault_app;
                REVOKE UPDATE, DELETE ON audit_events FROM clientvault_app;
                REVOKE DELETE ON firms, transactions, ledger_entries, approval_decisions, deletion_records FROM clientvault_app;
            END IF;
        END $$;
        """
    )


def _seed_rbac() -> None:
    roles_table = sa.table(
        "roles",
        sa.column("id", postgresql.UUID(as_uuid=True)),
        sa.column("firm_id", postgresql.UUID(as_uuid=True)),
        sa.column("code", sa.String),
        sa.column("name", sa.String),
        sa.column("description", sa.Text),
        sa.column("is_system", sa.Boolean),
    )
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

    role_ids = {
        "firm_admin": uuid.UUID("10000000-0000-4000-8000-000000000001"),
        "partner_approver": uuid.UUID("10000000-0000-4000-8000-000000000002"),
        "senior_accountant": uuid.UUID("10000000-0000-4000-8000-000000000003"),
        "staff_preparer": uuid.UUID("10000000-0000-4000-8000-000000000004"),
        "read_only_auditor": uuid.UUID("10000000-0000-4000-8000-000000000005"),
    }

    op.bulk_insert(
        roles_table,
        [
            {"id": role_ids["firm_admin"], "firm_id": None, "code": "firm_admin", "name": "Firm Administrator", "description": "Tenant administration, membership management, and retention governance.", "is_system": True},
            {"id": role_ids["partner_approver"], "firm_id": None, "code": "partner_approver", "name": "Partner / Approver", "description": "Final approval authority for exceptions, ledger adjustments, and period close sign-off.", "is_system": True},
            {"id": role_ids["senior_accountant"], "firm_id": None, "code": "senior_accountant", "name": "Senior Accountant", "description": "Reconciliation execution, exception investigation, and reviewer sign-off.", "is_system": True},
            {"id": role_ids["staff_preparer"], "firm_id": None, "code": "staff_preparer", "name": "Staff Preparer", "description": "Document upload, investigation preparation, and evidence requests without approval rights.", "is_system": True},
            {"id": role_ids["read_only_auditor"], "firm_id": None, "code": "read_only_auditor", "name": "Read-Only Auditor", "description": "Read-only inspection across ledgers, exceptions, evidence, and audit trails.", "is_system": True},
        ],
    )

    perm_defs = [
        ("exceptions:read", "exceptions", "View exceptions and discrepancy queues."),
        ("exceptions:investigate", "exceptions", "Record investigation notes and evidence links."),
        ("exceptions:assign", "exceptions", "Assign exception ownership."),
        ("exceptions:review", "exceptions", "Mark exceptions as reviewed."),
        ("exceptions:approve", "exceptions", "Approve exception resolution decisions."),
        ("reconciliation:read", "reconciliation", "View reconciliation runs and matches."),
        ("reconciliation:run", "reconciliation", "Initiate reconciliation runs."),
        ("adjustments:approve", "ledger", "Approve posted adjustment entries."),
        ("close:signoff", "close", "Sign off and close accounting periods."),
        ("documents:read", "documents", "Read document metadata and linked evidence."),
        ("documents:upload", "documents", "Upload supporting financial evidence."),
        ("audit:read", "audit", "Read immutable audit trail records."),
        ("retention:manage", "governance", "Manage retention policies and deletion workflows."),
        ("users:manage", "tenant", "Manage firm memberships and roles."),
    ]
    perm_ids = {
        code: uuid.uuid5(uuid.NAMESPACE_DNS, f"clientvault.perm.{code}")
        for code, _, _ in perm_defs
    }
    op.bulk_insert(
        permissions_table,
        [
            {"id": perm_ids[code], "code": code, "domain": domain, "description": desc}
            for code, domain, desc in perm_defs
        ],
    )

    role_matrix = {
        "firm_admin": [code for code, _, _ in perm_defs],
        "partner_approver": [
            "exceptions:read", "exceptions:investigate", "exceptions:assign",
            "exceptions:review", "exceptions:approve", "reconciliation:read",
            "reconciliation:run", "adjustments:approve", "close:signoff",
            "documents:read", "documents:upload", "audit:read",
        ],
        "senior_accountant": [
            "exceptions:read", "exceptions:investigate", "exceptions:assign",
            "exceptions:review", "reconciliation:read", "reconciliation:run",
            "documents:read", "documents:upload", "audit:read",
        ],
        "staff_preparer": [
            "exceptions:read", "exceptions:investigate", "reconciliation:read",
            "documents:read", "documents:upload",
        ],
        "read_only_auditor": [
            "exceptions:read", "reconciliation:read", "documents:read", "audit:read",
        ],
    }

    rp_rows = [
        {"role_id": role_ids[r_code], "permission_id": perm_ids[p_code]}
        for r_code, p_codes in role_matrix.items()
        for p_code in p_codes
    ]
    op.bulk_insert(rp_table, rp_rows)


def downgrade() -> None:
    triggers = (
        ("trg_documents_legal_hold", "documents"),
        ("trg_periods_transition", "accounting_periods"),
        ("trg_exceptions_transition", "exceptions"),
        ("trg_ledger_entries_immutable", "ledger_entries"),
        ("trg_transactions_immutable", "transactions"),
        ("trg_audit_events_immutable", "audit_events"),
    )
    for trg_name, table_name in triggers:
        op.execute(f"DROP TRIGGER IF EXISTS {trg_name} ON {table_name}")

    for fn_name in (
        "cv_enforce_document_legal_hold",
        "cv_enforce_period_transition",
        "cv_enforce_exception_transition",
        "cv_enforce_financial_immutability",
        "cv_prevent_audit_mutation",
    ):
        op.execute(f"DROP FUNCTION IF EXISTS {fn_name}()")

    for table in reversed(
        [
            "firms",
            "users",
            "roles",
            "permissions",
            "role_permissions",
            "firm_memberships",
            "clients",
            "accounting_periods",
            "close_checklist_items",
            "chart_of_accounts",
            "financial_accounts",
            "transactions",
            "ledger_entries",
            "reconciliation_runs",
            "reconciliation_matches",
            "exceptions",
            "investigation_records",
            "retention_policies",
            "documents",
            "evidence_links",
            "approval_decisions",
            "comments",
            "assignments",
            "audit_events",
            "background_jobs",
            "system_configurations",
            "deletion_records",
        ]
    ):
        op.drop_table(table)
