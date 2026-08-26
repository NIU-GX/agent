"""online judge scores: sampled traffic evaluation and drift tracking

Revision ID: 20260826_04
Revises: 20260826_03
Create Date: 2026-08-26
"""

from alembic import op
import sqlalchemy as sa


revision = "20260826_04"
down_revision = "20260826_03"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "eval_online_scores",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("message_id", sa.String(length=64), nullable=False),
        sa.Column("session_id", sa.String(length=128), nullable=True),
        sa.Column("trace_id", sa.String(length=128), nullable=True),
        sa.Column("question", sa.Text(), nullable=False, server_default=""),
        sa.Column("answer_snippet", sa.Text(), nullable=False, server_default=""),
        sa.Column("score_relevancy", sa.Float(), nullable=True),
        sa.Column("score_overall", sa.Float(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_eval_online_scores_message", "eval_online_scores", ["message_id"], unique=True)
    op.create_index("ix_eval_online_scores_session", "eval_online_scores", ["session_id"])
    op.create_index("ix_eval_online_scores_created", "eval_online_scores", ["created_at"])


def downgrade() -> None:
    op.drop_index("ix_eval_online_scores_created", table_name="eval_online_scores")
    op.drop_index("ix_eval_online_scores_session", table_name="eval_online_scores")
    op.drop_index("ix_eval_online_scores_message", table_name="eval_online_scores")
    op.drop_table("eval_online_scores")
