"""Phase 2 role grant hardening on global catalog and migration metadata tables.

Revision ID: 20261212_0002
Revises: 20261209_0001
Create Date: 2026-12-12 22:15:00+00:00
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "20261212_0002"
down_revision: Union[str, None] = "20261209_0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Restrict unnecessary write privileges for clientvault_app on non-RLS catalog/meta tables."""
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'clientvault_app') THEN
                REVOKE INSERT, UPDATE, DELETE ON permissions, role_permissions FROM clientvault_app;
                IF to_regclass('public.alembic_version') IS NOT NULL THEN
                    REVOKE INSERT, UPDATE, DELETE ON alembic_version FROM clientvault_app;
                END IF;
            END IF;
        END $$;
        """
    )


def downgrade() -> None:
    """Restore pre-0002 table grants for clientvault_app."""
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'clientvault_app') THEN
                GRANT INSERT, UPDATE ON permissions, role_permissions TO clientvault_app;
                IF to_regclass('public.alembic_version') IS NOT NULL THEN
                    GRANT INSERT, UPDATE ON alembic_version TO clientvault_app;
                END IF;
            END IF;
        END $$;
        """
    )
