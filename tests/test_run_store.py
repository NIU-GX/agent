"""运行登记 store 测试：状态机、终态幂等、度量字段与隔离查询。"""

from __future__ import annotations

import pytest

pytest.importorskip("aiosqlite")


@pytest.mark.asyncio
async def test_run_lifecycle_create_running_finish():
    from shared.db import Database
    from shared.run_store import AgentRunStore, FINALE_STATES

    db = Database(dsn="sqlite+aiosqlite:///:memory:")
    await db.create_tables()
    store = AgentRunStore(db)

    row = await store.create(
        run_id="run-1",
        session_id="sess-a",
        strategy="react",
        trace_id="trace-1",
        tenant_id="t1",
    )
    assert row["status"] == "running"
    assert row["steps"] == 0
    assert row["ended_at"] is None

    running = await store.mark_running("run-1")
    assert running["status"] == "running"

    finished = await store.finish(
        "run-1",
        "succeeded",
        steps=3,
        prompt_tokens=500,
        completion_tokens=230,
        compactions=1,
        langfuse_url="http://lf/trace/trace-2",
    )
    assert finished["status"] == "succeeded"
    assert finished["steps"] == 3
    assert finished["prompt_tokens"] == 500
    assert finished["completion_tokens"] == 230
    assert finished["compactions"] == 1
    assert finished["ended_at"] is not None


@pytest.mark.asyncio
async def test_finish_is_idempotent_on_terminal_states():
    from shared.db import Database
    from shared.run_store import AgentRunStore

    db = Database(dsn="sqlite+aiosqlite:///:memory:")
    await db.create_tables()
    store = AgentRunStore(db)

    await store.create(run_id="r2", session_id="s", status="running")
    first = await store.finish("r2", "failed", error="boom")
    # 终态幂等：再次 finish 不覆盖
    second = await store.finish("r2", "succeeded", steps=9)
    assert second["status"] == "failed"
    assert second["error"] == "boom"
    assert second["steps"] == 0
    assert first["ended_at"] == second["ended_at"]

    # mark_running 不回退终态
    reverted = await store.mark_running("r2")
    assert reverted["status"] == "failed"


@pytest.mark.asyncio
async def test_hitl_terminal_state_and_resume_new_row():
    from shared.db import Database
    from shared.run_store import STATUS_AWAITING_HITL, AgentRunStore

    db = Database(dsn="sqlite+aiosqlite:///:memory:")
    await db.create_tables()
    store = AgentRunStore(db)

    await store.create(run_id="r3", session_id="s1")
    await store.finish("r3", STATUS_AWAITING_HITL)
    got = await store.get("r3")
    assert got["status"] == STATUS_AWAITING_HITL

    # 恢复段开新行
    await store.create(run_id="r4", session_id="s1")
    await store.finish("r4", "succeeded", steps=2)
    rows = await store.list_by_session("s1")
    statuses = {row["run_id"]: row["status"] for row in rows}
    assert statuses == {"r3": STATUS_AWAITING_HITL, "r4": "succeeded"}


@pytest.mark.asyncio
async def test_tenant_isolation_and_indexes_exist():
    from shared.db import Database
    from shared.run_store import AgentRunRow, AgentRunStore

    db = Database(dsn="sqlite+aiosqlite:///:memory:")
    await db.create_tables()
    store = AgentRunStore(db)

    await store.create(run_id="a", session_id="sa", tenant_id="t1")
    await store.create(run_id="b", session_id="sb", tenant_id="t2")
    mine = await store.list_by_session("sb", tenant_id="t1")  # 租户不匹配 → 空
    assert mine == []
    theirs = await store.list_by_session("sb", tenant_id="t2")
    assert [r["run_id"] for r in theirs] == ["b"]

    names = {ix.name for ix in AgentRunRow.__table__.indexes}
    assert "ix_agent_runs_tenant_session_created" in names
    assert "ix_agent_runs_status_created" in names


@pytest.mark.asyncio
async def test_upsert_compat_keeps_pointer_fields():
    """兼容旧指针写入路径：补齐指针字段但不改写终态。"""
    from shared.db import Database
    from shared.run_store import AgentRunStore

    db = Database(dsn="sqlite+aiosqlite:///:memory:")
    await db.create_tables()
    store = AgentRunStore(db)

    await store.upsert(run_id="u1", session_id="us", strategy="react", status="running", tenant_id="t1")
    await store.finish("u1", "succeeded", steps=1)
    updated = await store.upsert(run_id="u1", session_id="us", trace_id="tr-9", status="started")
    assert updated["status"] == "succeeded"  # 终态不被回退
    assert updated["trace_id"] == "tr-9"
