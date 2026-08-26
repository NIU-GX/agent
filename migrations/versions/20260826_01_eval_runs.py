"""eval runs persistence: run-level records and per-case details

Revision ID: 20260826_01
Revises: 20260825_01
Create Date: 2026-08-26
"""

from alembic import op
import sqlalchemy as sa


revision = "20260826_01"
down_revision = "20260825_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "eval_runs",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("trigger", sa.String(length=32), nullable=False, server_default="manual"),
        sa.Column("dataset_ref", sa.String(length=256), nullable=False, server_default=""),
        sa.Column("dataset_fingerprint", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("metrics_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("config_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="finished"),
        sa.Column("case_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("detail_truncated", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("duration_ms", sa.Float(), nullable=False, server_default="0"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_eval_runs_kind", "eval_runs", ["kind"])
    op.create_index("ix_eval_runs_created_at", "eval_runs", ["created_at"])

    op.create_table(
        "eval_run_details",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("run_id", sa.String(length=64), nullable=False),
        sa.Column("question", sa.Text(), nullable=False, server_default=""),
        sa.Column("score", sa.Float(), nullable=True),
        sa.Column("passed", sa.Boolean(), nullable=True),
        sa.Column("latency_ms", sa.Float(), nullable=True),
        sa.Column("output_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_eval_run_details_run_id", "eval_run_details", ["run_id"])


def downgrade() -> None:
    op.drop_index("ix_eval_run_details_run_id", table_name="eval_run_details")
    op.drop_table("eval_run_details")
    op.drop_index("ix_eval_runs_created_at", table_name="eval_runs")
    op.drop_index("ix_eval_runs_kind", table_name="eval_runs")
    op.drop_table("eval_runs")
