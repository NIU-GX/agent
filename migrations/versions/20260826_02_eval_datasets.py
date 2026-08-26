"""eval datasets governance: dataset entities and versioned cases

Revision ID: 20260826_02
Revises: 20260826_01
Create Date: 2026-08-26
"""

from alembic import op
import sqlalchemy as sa


revision = "20260826_02"
down_revision = "20260826_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "eval_datasets",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("tags_json", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("latest_version", sa.Integer(), nullable=False, server_default="1"),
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
        sa.UniqueConstraint("name", name="uq_eval_datasets_name"),
    )

    op.create_table(
        "eval_dataset_cases",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("dataset_id", sa.String(length=64), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("question_hash", sa.String(length=64), nullable=False),
        sa.Column("golden_doc_ids_json", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("golden_chunks_json", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("query_variants_json", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("provenance_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("external_key", sa.String(length=128), nullable=True),
        sa.Column("resolved", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_eval_dataset_cases_ds", "eval_dataset_cases", ["dataset_id"])
    op.create_index("ix_eval_dataset_cases_version", "eval_dataset_cases", ["version"])
    op.create_index("ix_eval_dataset_cases_qhash", "eval_dataset_cases", ["question_hash"])
    op.create_index("ix_eval_dataset_cases_extkey", "eval_dataset_cases", ["external_key"])


def downgrade() -> None:
    op.drop_index("ix_eval_dataset_cases_extkey", table_name="eval_dataset_cases")
    op.drop_index("ix_eval_dataset_cases_qhash", table_name="eval_dataset_cases")
    op.drop_index("ix_eval_dataset_cases_version", table_name="eval_dataset_cases")
    op.drop_index("ix_eval_dataset_cases_ds", table_name="eval_dataset_cases")
    op.drop_table("eval_dataset_cases")
    op.drop_table("eval_datasets")
