"""eval run baseline marker for regression gating

Revision ID: 20260826_03
Revises: 20260826_02
Create Date: 2026-08-26
"""

from alembic import op
import sqlalchemy as sa


revision = "20260826_03"
down_revision = "20260826_02"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "eval_runs",
        sa.Column("is_baseline", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )
    op.create_index("ix_eval_runs_kind_baseline", "eval_runs", ["kind", "is_baseline"])


def downgrade() -> None:
    op.drop_index("ix_eval_runs_kind_baseline", table_name="eval_runs")
    op.drop_column("eval_runs", "is_baseline")
