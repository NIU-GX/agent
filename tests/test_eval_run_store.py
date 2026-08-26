"""评测运行持久化 store 测试：落库、归一化、截断与过滤查询。"""

from __future__ import annotations

import pytest

pytest.importorskip("aiosqlite")


@pytest.mark.asyncio
async def test_create_and_get_run_with_details():
    from shared.db import Database
    from shared.eval_run_store import EvalRunStore

    db = Database(dsn="sqlite+aiosqlite:///:memory:")
    await db.create_tables()
    store = EvalRunStore(db)

    record = await store.create_run(
        kind="retrieval",
        trigger="ci",
        dataset_ref="rag_qa.jsonl",
        metrics={"hit_at_k": 1.0, "n": 2},
        config={"git_sha": "abc1234"},
        details=[
            {"question": "q1", "ok": True},
            {"question": "q2", "ok": False, "hit": 0.5},
        ],
        duration_ms=12.5,
    )
    assert record["kind"] == "retrieval"
    assert record["trigger"] == "ci"
    assert record["dataset_ref"] == "rag_qa.jsonl"
    assert record["case_count"] == 2
    assert record["metrics"]["hit_at_k"] == 1.0
    assert record["config"]["git_sha"] == "abc1234"
    assert record["duration_ms"] == 12.5
    assert len(record["details"]) == 2
    first = record["details"][0]
    assert first["question"] == "q1"
    assert first["passed"] is True
    second = record["details"][1]
    # ok 缺失布尔语义时从数值字段兜底取 score
    assert second["passed"] is False
    assert second["score"] == 0.5


@pytest.mark.asyncio
async def test_list_runs_filter_and_count():
    from shared.db import Database
    from shared.eval_run_store import EvalRunStore

    db = Database(dsn="sqlite+aiosqlite:///:memory:")
    await db.create_tables()
    store = EvalRunStore(db)

    for i in range(3):
        await store.create_run(kind="retrieval" if i < 2 else "trajectory")
    items = await store.list_runs(kind="retrieval", limit=10)
    assert len(items) == 2
    assert all(r["kind"] == "retrieval" for r in items)
    assert await store.count_runs() == 3
    assert await store.count_runs(kind="trajectory") == 1
    # 分页 limit 生效
    assert len(await store.list_runs(limit=2)) == 2


@pytest.mark.asyncio
async def test_get_missing_run_returns_none():
    from shared.db import Database
    from shared.eval_run_store import EvalRunStore

    db = Database(dsn="sqlite+aiosqlite:///:memory:")
    await db.create_tables()
    store = EvalRunStore(db)
    assert await store.get_run("nope") is None


@pytest.mark.asyncio
async def test_details_truncated_to_cap():
    from shared.db import Database
    from shared.eval_run_store import MAX_DETAILS_PER_RUN, EvalRunStore

    db = Database(dsn="sqlite+aiosqlite:///:memory:")
    await db.create_tables()
    store = EvalRunStore(db)

    details = [{"question": f"q{i}", "ok": True} for i in range(MAX_DETAILS_PER_RUN + 50)]
    record = await store.create_run(kind="safety", details=details)
    assert record["detail_truncated"] is True
    assert record["case_count"] == MAX_DETAILS_PER_RUN + 50 or record["case_count"] >= MAX_DETAILS_PER_RUN
    assert len(record["details"]) == MAX_DETAILS_PER_RUN
