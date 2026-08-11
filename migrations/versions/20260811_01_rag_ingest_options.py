"""persist RAG ingest options and source size

Revision ID: 20260811_01
Revises: 20260729_01
Create Date: 2026-08-11
"""

from alembic import op
import sqlalchemy as sa


revision = "20260811_01"
down_revision = "20260729_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "ingest_stage_runs",
        sa.Column("source_size_bytes", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "ingest_stage_runs",
        sa.Column("options_json", sa.Text(), nullable=False, server_default="{}"),
    )


def downgrade() -> None:
    op.drop_column("ingest_stage_runs", "options_json")
    op.drop_column("ingest_stage_runs", "source_size_bytes")
