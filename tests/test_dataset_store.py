"""数据集实体 store 测试：幂等创建、版本化追加、去重、锚点解析状态。"""

from __future__ import annotations

import pytest

pytest.importorskip("aiosqlite")


@pytest.mark.asyncio
async def _store():
    from shared.dataset_store import EvalDatasetStore
    from shared.db import Database

    db = Database(dsn="sqlite+aiosqlite:///:memory:")
    await db.create_tables()
    return EvalDatasetStore(db)


@pytest.mark.asyncio
async def test_create_or_get_idempotent():
    store = await _store()
    ds1, created1 = await store.create_or_get(name="rag_qa", tags=["regression"])
    ds2, created2 = await store.create_or_get(name="rag_qa")
    assert created1 is True and created2 is False
    assert ds1["id"] == ds2["id"]
    assert ds2["tags"] == ["regression"]


@pytest.mark.asyncio
async def test_add_and_list_cases_with_versions():
    store = await _store()
    ds, _ = await store.create_or_get(name="ds_a")
    did = str(ds["id"])
    n1 = await store.add_cases(
        dataset_id=did,
        cases=[
            {"question": "q1", "golden_doc_ids": ["doc_1"], "golden_chunks": ["T > S"]},
            {"question": "q2"},
        ],
        bump_version=False,
    )
    assert n1 == 2
    # 新版本批量追加（回流场景）
    n2 = await store.add_cases(dataset_id=did, cases=[{"question": "q3"}], bump_version=True)
    assert n2 == 1
    entity = await store.get(did)
    assert entity is not None and entity["latest_version"] == 2 and entity["case_count"] == 3
    v1 = await store.list_cases(did, version=1)
    assert {c["question"] for c in v1} == {"q1", "q2"}
    rows = await store.eval_rows(did)
    assert len(rows) == 3 and all("question" in r for r in rows)


@pytest.mark.asyncio
async def test_preserves_non_canonical_fields_for_runner_rows():
    store = await _store()
    ds, _ = await store.create_or_get(name="agent_tasks")
    did = str(ds["id"])
    await store.add_cases(
        dataset_id=did,
        cases=[
            {
                "question": "q1",
                "strategy": "plan_execute",
                "expected_tools": ["retrieve"],
                "expected_skills": ["kb-qa"],
                "success_contains": "done",
            }
        ],
    )

    listed = await store.list_cases(did)
    assert listed[0]["extra"] == {
        "strategy": "plan_execute",
        "expected_tools": ["retrieve"],
        "expected_skills": ["kb-qa"],
        "success_contains": "done",
    }
    assert (await store.eval_rows(did))[0]["expected_tools"] == ["retrieve"]


@pytest.mark.asyncio
async def test_backfill_cases_restores_missing_extra_fields():
    store = await _store()
    ds, _ = await store.create_or_get(name="agent_tasks")
    did = str(ds["id"])
    await store.add_cases(dataset_id=did, cases=[{"question": "q1"}])

    updated = await store.backfill_cases(
        did,
        [{"question": "q1", "strategy": "react", "expected_tools": ["retrieve"]}],
    )

    assert updated == 1
    assert (await store.list_cases(did))[0]["extra"] == {
        "strategy": "react",
        "expected_tools": ["retrieve"],
    }


@pytest.mark.asyncio
async def test_dedup_by_hash_and_external_key():
    store = await _store()
    ds, _ = await store.create_or_get(name="ds_b")
    did = str(ds["id"])
    await store.add_cases(dataset_id=did, cases=[{"question": "重复问题"}], dedup_by_hash=True)
    again = await store.add_cases(
        dataset_id=did,
        cases=[
            {"question": "重复问题！"},  # 归一化后同 hash（忽略空白标点差异）
            {"question": "新问题", "external_key": "candidate:x1"},
        ],
        dedup_by_hash=True,
    )
    assert again == 1
    third = await store.add_cases(
        dataset_id=did,
        cases=[{"question": "另一问题", "external_key": "candidate:x1"}],
    )
    assert third == 0  # external_key 已存在被跳过


@pytest.mark.asyncio
async def test_pending_anchor_cases_and_resolve():
    store = await _store()
    ds, _ = await store.create_or_get(name="ds_c")
    did = str(ds["id"])
    await store.add_cases(
        dataset_id=did,
        cases=[
            {"question": "q_anchor", "golden_chunks": ["标题 > 小节"], "golden_doc_ids": []},
            {"question": "q_has_docs", "golden_chunks": ["X"], "golden_doc_ids": ["doc_z"]},
            {"question": "q_no_chunks"},
        ],
    )
    pending = await store.list_pending_anchor_cases()
    assert [p["question"] for p in pending] == ["q_anchor"]

    updated = await store.update_resolved(str(pending[0]["id"]), doc_ids=["doc_real"])
    assert updated is not None and updated["resolved"] is True
    assert updated["golden_doc_ids"] == ["doc_real"]
    # 解析后不再出现在待解析列表
    assert await store.list_pending_anchor_cases() == []
