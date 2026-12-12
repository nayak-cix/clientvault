"""Phase 3 IAM tables: sessions, invitations, auth tokens, MFA, security events, and custom-role RLS.

Revision ID: 20261212_0003
Revises: 20261212_0002
Create Date: 2026-12-12 22:45:00+00:00
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "20261212_0003"
down_revision: Union[str, None] = "20261212_0002"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 1. Extend users table with backward-compatible IAM lifecycle fields
    op.add_column("users", sa.Column("email_verified_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("users", sa.Column("failed_login_attempts", sa.Integer(), server_default=sa.text("0"), nullable=False))
    op.add_column("users", sa.Column("locked_until", sa.DateTime(timezone=True), nullable=True))
    op.add_column("users", sa.Column("password_changed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("users", sa.Column("suspended_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("users", sa.Column("deactivated_at", sa.DateTime(timezone=True), nullable=True))

    # 2. Opaque Server-Side User Sessions
    op.create_table(
        "user_sessions",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("csrf_token_hash", sa.String(length=64), nullable=False),
        sa.Column("active_firm_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("active_membership_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("mfa_verified", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("mfa_pending", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("ip_hash", sa.String(length=64), nullable=True),
        sa.Column("user_agent", sa.String(length=255), nullable=True),
        sa.Column("remember_me", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("idle_expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("absolute_expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), server_default=sa.text("timezone('UTC', now())"), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revocation_reason", sa.String(length=128), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("timezone('UTC', now())"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("timezone('UTC', now())"), nullable=False),
        sa.CheckConstraint("token_hash ~ '^[0-9a-f]{64}$'", name="ck_user_sessions_token_hash_sha256"),
        sa.CheckConstraint("csrf_token_hash ~ '^[0-9a-f]{64}$'", name="ck_user_sessions_csrf_hash_sha256"),
        sa.CheckConstraint("(active_firm_id IS NULL AND active_membership_id IS NULL) OR (active_firm_id IS NOT NULL AND active_membership_id IS NOT NULL)", name="ck_user_sessions_firm_membership_pair"),
        sa.CheckConstraint("NOT (mfa_pending = TRUE AND mfa_verified = TRUE)", name="ck_user_sessions_mfa_state_consistent"),
        sa.ForeignKeyConstraint(["active_firm_id"], ["firms.id"], name="fk_user_sessions_active_firm_id_firms", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["active_firm_id", "active_membership_id"], ["firm_memberships.firm_id", "firm_memberships.id"], name="fk_sessions_firm_membership", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name="fk_user_sessions_user_id_users", ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name="pk_user_sessions"),
        sa.UniqueConstraint("token_hash", name="uq_user_sessions_token_hash"),
    )
    op.create_index("ix_user_sessions_user_active", "user_sessions", ["user_id", "revoked_at"])
    op.create_index("ix_user_sessions_firm_active", "user_sessions", ["active_firm_id", "revoked_at"])

    # 3. Tenant-Scoped Firm Invitations (RLS + FORCE RLS)
    op.create_table(
        "firm_invitations",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("firm_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("role_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("invited_by_membership_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), server_default=sa.text("'pending'"), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("accepted_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("timezone('UTC', now())"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("timezone('UTC', now())"), nullable=False),
        sa.CheckConstraint("position('@' in email) > 1", name="ck_firm_invitations_email_format"),
        sa.CheckConstraint("token_hash ~ '^[0-9a-f]{64}$'", name="ck_firm_invitations_token_hash_sha256"),
        sa.CheckConstraint("status IN ('pending', 'accepted', 'revoked', 'expired')", name="ck_firm_invitations_status_valid"),
        sa.ForeignKeyConstraint(["accepted_by_user_id"], ["users.id"], name="fk_firm_invitations_accepted_by_user_id_users", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["firm_id"], ["firms.id"], name="fk_firm_invitations_firm_id_firms", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["firm_id", "invited_by_membership_id"], ["firm_memberships.firm_id", "firm_memberships.id"], name="fk_invitations_actor", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["role_id"], ["roles.id"], name="fk_firm_invitations_role_id_roles", ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name="pk_firm_invitations"),
        sa.UniqueConstraint("token_hash", name="uq_firm_invitations_token_hash"),
    )
    op.create_index("ix_firm_invitations_firm_email", "firm_invitations", ["firm_id", "email", "status"])

    op.execute("ALTER TABLE firm_invitations ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE firm_invitations FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY rls_firm_invitations_tenant_isolation ON firm_invitations
        FOR ALL
        USING (firm_id = NULLIF(current_setting('app.current_firm_id', true), '')::uuid)
        WITH CHECK (firm_id = NULLIF(current_setting('app.current_firm_id', true), '')::uuid);

        CREATE POLICY rls_firm_invitations_by_token ON firm_invitations
        FOR SELECT
        USING (token_hash = NULLIF(current_setting('app.current_invitation_token_hash', true), ''));
        """
    )

    # 4. Single-Use Auth Tokens (email verification, password reset)
    op.create_table(
        "user_auth_tokens",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("token_purpose", sa.String(length=32), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("timezone('UTC', now())"), nullable=False),
        sa.CheckConstraint("token_purpose IN ('email_verification', 'password_reset')", name="ck_user_auth_tokens_purpose_valid"),
        sa.CheckConstraint("token_hash ~ '^[0-9a-f]{64}$'", name="ck_user_auth_tokens_token_hash_sha256"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name="fk_user_auth_tokens_user_id_users", ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name="pk_user_auth_tokens"),
        sa.UniqueConstraint("token_hash", name="uq_user_auth_tokens_token_hash"),
    )
    op.create_index("ix_user_auth_tokens_user_purpose", "user_auth_tokens", ["user_id", "token_purpose", "consumed_at"])

    # 5. MFA Configuration & Single-Use Recovery Codes
    op.create_table(
        "user_mfa_configs",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("method", sa.String(length=32), server_default=sa.text("'totp'"), nullable=False),
        sa.Column("encrypted_secret", sa.Text(), nullable=False),
        sa.Column("encryption_key_id", sa.String(length=128), nullable=False),
        sa.Column("is_pending", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("enabled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("disabled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_verified_step", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("timezone('UTC', now())"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("timezone('UTC', now())"), nullable=False),
        sa.CheckConstraint("method IN ('totp')", name="ck_user_mfa_configs_method_valid"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name="fk_user_mfa_configs_user_id_users", ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name="pk_user_mfa_configs"),
        sa.UniqueConstraint("user_id", name="uq_user_mfa_configs_user_id"),
    )

    op.create_table(
        "user_mfa_recovery_codes",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("code_hash", sa.String(length=64), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("timezone('UTC', now())"), nullable=False),
        sa.CheckConstraint("code_hash ~ '^[0-9a-f]{64}$'", name="ck_user_mfa_recovery_codes_code_hash_sha256"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name="fk_user_mfa_recovery_codes_user_id_users", ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name="pk_user_mfa_recovery_codes"),
    )
    op.create_index("ix_user_mfa_recovery_user", "user_mfa_recovery_codes", ["user_id", "used_at", "revoked_at"])

    # 6. Append-Only Global Security Events Log (immutable via trigger)
    op.create_table(
        "security_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("event_type", sa.String(length=80), nullable=False),
        sa.Column("severity", sa.String(length=16), server_default=sa.text("'info'"), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("firm_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("ip_hash", sa.String(length=64), nullable=True),
        sa.Column("correlation_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("request_id", sa.String(length=128), nullable=True),
        sa.Column("details", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), server_default=sa.text("timezone('UTC', now())"), nullable=False),
        sa.CheckConstraint("severity IN ('info', 'low', 'medium', 'high', 'critical')", name="ck_security_events_severity_valid"),
        sa.ForeignKeyConstraint(["firm_id"], ["firms.id"], name="fk_security_events_firm_id_firms", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name="fk_security_events_user_id_users", ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name="pk_security_events"),
    )
    op.create_index("ix_security_events_occurred", "security_events", ["occurred_at"])
    op.create_index("ix_security_events_user_type", "security_events", ["user_id", "event_type"])

    op.execute(
        """
        CREATE TRIGGER trg_security_events_immutable
        BEFORE UPDATE OR DELETE ON security_events
        FOR EACH ROW EXECUTE FUNCTION cv_prevent_audit_mutation();
        """
    )

    # 7. Protect role_permissions with FORCE RLS so runtime can manage firm custom roles only
    op.execute("ALTER TABLE role_permissions ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE role_permissions FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY rls_role_permissions_read ON role_permissions
        FOR SELECT
        USING (
            EXISTS (
                SELECT 1 FROM roles r
                WHERE r.id = role_id
                  AND (r.firm_id IS NULL OR r.firm_id = NULLIF(current_setting('app.current_firm_id', true), '')::uuid)
            )
        );

        CREATE POLICY rls_role_permissions_firm_insert ON role_permissions
        FOR INSERT
        WITH CHECK (
            EXISTS (
                SELECT 1 FROM roles r
                WHERE r.id = role_id
                  AND r.firm_id IS NOT NULL
                  AND r.firm_id = NULLIF(current_setting('app.current_firm_id', true), '')::uuid
            )
        );

        CREATE POLICY rls_role_permissions_firm_delete ON role_permissions
        FOR DELETE
        USING (
            EXISTS (
                SELECT 1 FROM roles r
                WHERE r.id = role_id
                  AND r.firm_id IS NOT NULL
                  AND r.firm_id = NULLIF(current_setting('app.current_firm_id', true), '')::uuid
            )
        );
        """
    )

    # 7b. Scoped self-read RLS policies for authenticated membership discovery & login firm resolution
    op.execute(
        """
        CREATE POLICY rls_firm_memberships_self_read ON firm_memberships
        FOR SELECT
        USING (user_id = NULLIF(current_setting('app.current_user_id', true), '')::uuid);

        CREATE POLICY rls_firms_member_read ON firms
        FOR SELECT
        USING (
            EXISTS (
                SELECT 1 FROM firm_memberships fm
                WHERE fm.firm_id = firms.id
                  AND fm.user_id = NULLIF(current_setting('app.current_user_id', true), '')::uuid
                  AND fm.status = 'active'
            )
        );
        """
    )

    # 8. Least-privilege runtime grants for Phase 3 tables
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'clientvault_app') THEN
                GRANT SELECT, INSERT, UPDATE ON user_sessions, firm_invitations, user_auth_tokens, user_mfa_configs, user_mfa_recovery_codes TO clientvault_app;
                GRANT SELECT, INSERT ON security_events TO clientvault_app;
                GRANT SELECT, INSERT, DELETE ON role_permissions TO clientvault_app;
            END IF;
        END $$;
        """
    )


def downgrade() -> None:
    op.execute("DROP POLICY IF EXISTS rls_firms_member_read ON firms")
    op.execute("DROP POLICY IF EXISTS rls_firm_memberships_self_read ON firm_memberships")
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'clientvault_app') THEN
                REVOKE INSERT, DELETE ON role_permissions FROM clientvault_app;
            END IF;
        END $$;
        """
    )
    op.execute("DROP POLICY IF EXISTS rls_role_permissions_firm_delete ON role_permissions")
    op.execute("DROP POLICY IF EXISTS rls_role_permissions_firm_insert ON role_permissions")
    op.execute("DROP POLICY IF EXISTS rls_role_permissions_read ON role_permissions")
    op.execute("ALTER TABLE role_permissions NO FORCE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE role_permissions DISABLE ROW LEVEL SECURITY")

    op.execute("DROP TRIGGER IF EXISTS trg_security_events_immutable ON security_events")

    op.drop_table("security_events")
    op.drop_table("user_mfa_recovery_codes")
    op.drop_table("user_mfa_configs")
    op.drop_table("user_auth_tokens")
    op.drop_table("firm_invitations")
    op.drop_table("user_sessions")

    op.drop_column("users", "deactivated_at")
    op.drop_column("users", "suspended_at")
    op.drop_column("users", "password_changed_at")
    op.drop_column("users", "locked_until")
    op.drop_column("users", "failed_login_attempts")
    op.drop_column("users", "email_verified_at")
