"""agent run registry: state machine fields and metrics

Revision ID: 20260825_01
Revises: 20260824_03
Create Date: 2026-08-25

agent_runs 表此前仅由开发期 auto-create 建立且未纳入 alembic；
本迁移对已存在的旧指针表补齐状态机与度量列，缺失表则整体创建。
"""

import sqlalchemy as sa
from alembic import op

revision = "20260825_01"
down_revision = "20260824_03"
branch_labels = None
depends_on = None

_EXPECTED_COLUMNS = {
    "steps": sa.Integer(),
    "prompt_tokens": sa.Integer(),
    "completion_tokens": sa.Integer(),
    "compactions": sa.Integer(),
}

_TEXT_COLUMNS = {"error"}
_DATETIME_COLUMNS = {"ended_at"}


def _existing_columns(inspector, table: str) -> set[str]:
    if not inspector.has_table(table):
        return set()
    return {col["name"] for col in inspector.get_columns(table)}


def _existing_indexes(inspector, table: str) -> set[str]:
    if not inspector.has_table(table):
        return set()
    return {ix["name"] for ix in inspector.get_indexes(table)}


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    if not inspector.has_table("agent_runs"):
        op.create_table(
            "agent_runs",
            sa.Column("id", sa.String(length=64), primary_key=True),
            sa.Column("session_id", sa.String(length=64), nullable=False),
            sa.Column("trace_id", sa.String(length=128), nullable=True),
            sa.Column("langfuse_url", sa.String(length=1024), nullable=True),
            sa.Column("strategy", sa.String(length=64), nullable=True),
            sa.Column("status", sa.String(length=32), nullable=False, server_default="running"),
            sa.Column("steps", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("prompt_tokens", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("completion_tokens", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("compactions", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("error", sa.Text(), nullable=True),
            sa.Column("tenant_id", sa.String(length=64), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        )
        _create_indexes({"ix_agent_runs_tenant_session_created", "ix_agent_runs_status_created"})
        return

    columns = _existing_columns(inspector, "agent_runs")
    for name, col_type in _EXPECTED_COLUMNS.items():
        if name not in columns:
            op.add_column(
                "agent_runs",
                sa.Column(name, col_type, nullable=False, server_default="0"),
            )
    for name in _TEXT_COLUMNS:
        if name not in columns:
            op.add_column("agent_runs", sa.Column(name, sa.Text(), nullable=True))
    for name in _DATETIME_COLUMNS:
        if name not in columns:
            op.add_column("agent_runs", sa.Column(name, sa.DateTime(timezone=True), nullable=True))

    # 旧 running 指针行按超时语义由查询侧视作 failed；此处统一归位为 failed 终态
    if "status" in columns:
        bind.execute(
            sa.text("UPDATE agent_runs SET status = 'failed', ended_at = updated_at "
                    "WHERE status IN ('started', 'running') AND ended_at IS NULL")
        )

    _create_indexes(_missing_indexes(inspector))


def _missing_indexes(inspector) -> set[str]:
    existing = _existing_indexes(inspector, "agent_runs")
    wanted = {
        "ix_agent_runs_tenant_session_created": ("tenant_id", "session_id", "created_at"),
        "ix_agent_runs_status_created": ("status", "created_at"),
    }
    return {name for name in wanted if name not in existing}


def _create_indexes(names: set[str]) -> None:
    specs = {
        "ix_agent_runs_tenant_session_created": ("tenant_id", "session_id", "created_at"),
        "ix_agent_runs_status_created": ("status", "created_at"),
    }
    for name in names:
        op.create_index(name, "agent_runs", list(specs[name]))


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_idx = _existing_indexes(inspector, "agent_runs") if inspector.has_table("agent_runs") else set()
    for name in ("ix_agent_runs_status_created", "ix_agent_runs_tenant_session_created"):
        if name in existing_idx:
            op.drop_index(name, table_name="agent_runs")
    columns = _existing_columns(inspector, "agent_runs")
    for name in ("ended_at", "error", "compactions", "completion_tokens", "prompt_tokens", "steps"):
        if name in columns:
            op.drop_column("agent_runs", name)
