"""add voice transcript audit and media publication policy

Revision ID: 20260812_01
Revises: 20260811_01
"""

from alembic import op
import sqlalchemy as sa


revision = "20260812_01"
down_revision = "20260811_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("knowledge_bases", sa.Column("media_publish_mode", sa.String(length=16), nullable=False, server_default="auto"))
    op.create_table(
        "voice_transcripts",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column("tenant_id", sa.String(length=64), nullable=False, index=True),
        sa.Column("principal_id", sa.String(length=64), nullable=False, index=True),
        sa.Column("session_id", sa.String(length=128), nullable=True, index=True),
        sa.Column("object_key", sa.String(length=1024), nullable=False),
        sa.Column("content_type", sa.String(length=128), nullable=False),
        sa.Column("filename", sa.String(length=512), nullable=False),
        sa.Column("transcript", sa.Text(), nullable=False),
        sa.Column("segments_json", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("duration_ms", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("model", sa.String(length=128), nullable=True),
        sa.Column("provider_request_id", sa.String(length=128), nullable=True),
        sa.Column("source_deleted", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("voice_transcripts")
    op.drop_column("knowledge_bases", "media_publish_mode")
