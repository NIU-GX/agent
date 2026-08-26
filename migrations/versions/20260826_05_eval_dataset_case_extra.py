"""preserve non-canonical fields for eval dataset cases

Revision ID: 20260826_05
Revises: 20260826_04
Create Date: 2026-08-26
"""

import sqlalchemy as sa
from alembic import op

revision = "20260826_05"
down_revision = "20260826_04"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "eval_dataset_cases",
        sa.Column("extra_json", sa.Text(), nullable=False, server_default="{}"),
    )


def downgrade() -> None:
    op.drop_column("eval_dataset_cases", "extra_json")
