"""MC-02A FX snapshot concurrency integrity: partial unique indexes & revaluation-supersedes invariant.

Revision ID: 20261218_0012
Revises: 20261218_0011
Create Date: 2026-12-18 23:05:00+00:00
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261218_0012"
down_revision = "20261218_0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_check_constraint(
        "ck_fx_translation_snapshots_revaluation_supersedes_consistent",
        "fx_translation_snapshots",
        "(is_revaluation = false AND supersedes_snapshot_id IS NULL) "
        "OR (is_revaluation = true AND supersedes_snapshot_id IS NOT NULL)",
    )
    op.create_index(
        "uq_fxsnap_initial_once",
        "fx_translation_snapshots",
        [
            "firm_id",
            "source_object_type",
            "source_object_id",
            "target_currency",
            "target_scope",
        ],
        unique=True,
        postgresql_where=sa.text("is_revaluation = false"),
    )
    op.create_index(
        "uq_fxsnap_linear_supersession",
        "fx_translation_snapshots",
        ["firm_id", "supersedes_snapshot_id"],
        unique=True,
        postgresql_where=sa.text("supersedes_snapshot_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index(
        "uq_fxsnap_linear_supersession", table_name="fx_translation_snapshots"
    )
    op.drop_index("uq_fxsnap_initial_once", table_name="fx_translation_snapshots")
    op.drop_constraint(
        "ck_fx_translation_snapshots_revaluation_supersedes_consistent",
        "fx_translation_snapshots",
        type_="check",
    )
