"""离线验证 agent_run_registry 迁移（SQLite）：

- 分支 A：库中无 agent_runs 表 → 整表创建 + 两索引
- 分支 B：存在旧指针表 → 补列、归位 running 指针行、补索引
用法：python scripts/verify_migration_sqlite.py
"""

from __future__ import annotations

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import sqlalchemy as sa
from alembic import command
from alembic.config import Config

TMP = pathlib.Path("data/tmp_migrate_verify.db")


def _fresh_config() -> Config:
    cfg = Config("alembic.ini")
    cfg.set_main_option("script_location", "migrations")
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{TMP.as_posix()}")
    return cfg


def _cols(engine):
    insp = sa.inspect(engine)
    return {c["name"] for c in insp.get_columns("agent_runs")}


def _indexes(engine):
    insp = sa.inspect(engine)
    return {ix["name"] for ix in insp.get_indexes("agent_runs")}


def main() -> int:
    if TMP.exists():
        TMP.unlink()
    cfg = _fresh_config()

    # 分支 A：空库直接升到 head（agent_runs 不存在 → 创建）
    command.upgrade(cfg, "head")
    engine = sa.create_engine(f"sqlite:///{TMP.as_posix()}")
    cols = _cols(engine)
    need = {"steps", "prompt_tokens", "completion_tokens", "compactions", "error", "ended_at"}
    missing = need - cols
    assert not missing, f"branch A missing columns: {missing}"
    idx = _indexes(engine)
    assert "ix_agent_runs_tenant_session_created" in idx, idx
    assert "ix_agent_runs_status_created" in idx, idx
    print("[PASS] branch A: empty db -> table created with metrics + indexes")

    # 分支 B：回退本迁移，手工把表降级为旧指针 schema，再次升级
    command.downgrade(cfg, "20260824_03")
    with engine.begin() as conn:
        conn.execute(sa.text("DROP TABLE IF EXISTS agent_runs"))
        conn.execute(
            sa.text(
                """
                CREATE TABLE agent_runs (
                    id VARCHAR(64) PRIMARY KEY,
                    session_id VARCHAR(64) NOT NULL,
                    trace_id VARCHAR(128),
                    langfuse_url VARCHAR(1024),
                    strategy VARCHAR(64),
                    status VARCHAR(32) NOT NULL DEFAULT 'running',
                    tenant_id VARCHAR(64),
                    created_at DATETIME NOT NULL,
                    updated_at DATETIME NOT NULL
                )
                """
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO agent_runs (id, session_id, status, created_at, updated_at) "
                "VALUES ('legacy-1', 's', 'running', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
            )
        )
    command.upgrade(cfg, "head")
    cols_b = _cols(engine)
    missing_b = need - cols_b
    assert not missing_b, f"branch B missing columns: {missing_b}"
    idx_b = _indexes(engine)
    assert "ix_agent_runs_tenant_session_created" in idx_b
    assert "ix_agent_runs_status_created" in idx_b
    with engine.connect() as conn:
        status = conn.execute(
            sa.text("SELECT status FROM agent_runs WHERE id='legacy-1'")
        ).scalar_one()
    assert status == "failed", f"legacy running pointer should be parked to failed, got {status}"
    print("[PASS] branch B: legacy pointer table upgraded; running row parked to failed")

    engine.dispose()
    TMP.unlink(missing_ok=True)
    print("migration verification OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
