"""stage artifacts: stats, lineage, duration, error_code

Revision ID: 20260824_01
Revises: 20260812_01
Create Date: 2026-08-24
"""

from alembic import op
import sqlalchemy as sa


revision = "20260824_01"
down_revision = "20260812_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "ingest_stage_runs",
        sa.Column("stats_json", sa.Text(), nullable=False, server_default="{}"),
    )
    op.add_column(
        "ingest_stage_runs",
        sa.Column("prev_payload_ref", sa.String(length=1024), nullable=True),
    )
    op.add_column(
        "ingest_stage_runs",
        sa.Column("duration_ms", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "ingest_stage_runs",
        sa.Column("error_code", sa.String(length=64), nullable=True),
    )
    # embedding 版本迁移：KB 当前/目标版本 + 文档版本克隆血缘
    op.add_column(
        "knowledge_bases",
        sa.Column("embedding_version", sa.String(length=64), nullable=False, server_default="default"),
    )
    op.add_column(
        "knowledge_bases",
        sa.Column("embedding_target_version", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "document_versions",
        sa.Column("clone_of_version_id", sa.String(length=64), nullable=True),
    )
    op.create_index("ix_clone_of_version_id", "document_versions", ["clone_of_version_id"])


def downgrade() -> None:
    op.drop_index("ix_clone_of_version_id", table_name="document_versions")
    op.drop_column("document_versions", "clone_of_version_id")
    op.drop_column("knowledge_bases", "embedding_target_version")
    op.drop_column("knowledge_bases", "embedding_version")
    op.drop_column("ingest_stage_runs", "error_code")
    op.drop_column("ingest_stage_runs", "duration_ms")
    op.drop_column("ingest_stage_runs", "prev_payload_ref")
    op.drop_column("ingest_stage_runs", "stats_json")
