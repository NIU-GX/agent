"""eval case candidates: online badcase collection and annotation

Revision ID: 20260824_02
Revises: 20260824_01
Create Date: 2026-08-24
"""

from alembic import op
import sqlalchemy as sa


revision = "20260824_02"
down_revision = "20260824_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "eval_case_candidates",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column("kb_id", sa.String(length=64), nullable=True),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("question_hash", sa.String(length=64), nullable=False),
        sa.Column("source", sa.String(length=32), nullable=False, server_default="feedback"),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="pending"),
        sa.Column("top_score", sa.Float(), nullable=False, server_default="0"),
        sa.Column("reason", sa.Text(), nullable=False, server_default=""),
        sa.Column("session_id", sa.String(length=128), nullable=True),
        sa.Column("trace_id", sa.String(length=128), nullable=True),
        sa.Column("run_id", sa.String(length=64), nullable=True),
        sa.Column("golden_chunks_json", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("reviewed_by", sa.String(length=64), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_eval_case_tenant", "eval_case_candidates", ["tenant_id"])
    op.create_index("ix_eval_case_kb", "eval_case_candidates", ["kb_id"])
    op.create_index("ix_eval_case_question_hash", "eval_case_candidates", ["question_hash"])
    op.create_index("ix_eval_case_status", "eval_case_candidates", ["status"])


def downgrade() -> None:
    op.drop_index("ix_eval_case_status", table_name="eval_case_candidates")
    op.drop_index("ix_eval_case_question_hash", table_name="eval_case_candidates")
    op.drop_index("ix_eval_case_kb", table_name="eval_case_candidates")
    op.drop_index("ix_eval_case_tenant", table_name="eval_case_candidates")
    op.drop_table("eval_case_candidates")
