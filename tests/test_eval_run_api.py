"""eval runs 查询端点测试：以 fake container 直调端点函数，不拉起完整应用。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

pytest.importorskip("aiosqlite")


class _FakeRequest:
    def __init__(self, container) -> None:
        self.app = SimpleNamespace(state=SimpleNamespace(container=container))


@pytest.mark.asyncio
async def test_list_and_get_eval_runs_endpoints():
    from app.api.v1.eval_api import get_eval_run, list_eval_runs
    from fastapi import HTTPException
    from shared.db import Database
    from shared.eval_run_store import EvalRunStore

    db = Database(dsn="sqlite+aiosqlite:///:memory:")
    await db.create_tables()
    store = EvalRunStore(db)
    created = await store.create_run(kind="trajectory", metrics={"success_rate": 1.0})
    request = _FakeRequest(SimpleNamespace(eval_runs=store))

    listed = await list_eval_runs(request=request, kind=None, limit=10, offset=0, _=None)
    assert listed["total"] == 1
    assert listed["items"][0]["id"] == created["id"]
    assert listed["items"][0]["metrics"]["success_rate"] == 1.0

    filtered = await list_eval_runs(request=request, kind="retrieval", limit=10, offset=0, _=None)
    assert filtered["total"] == 0

    detail = await get_eval_run(run_id=str(created["id"]), request=request, _=None)
    assert detail["id"] == created["id"]
    assert isinstance(detail["details"], list)

    with pytest.raises(HTTPException) as exc:
        await get_eval_run(run_id="missing", request=request, _=None)
    assert exc.value.status_code == 404


def test_effective_dataset_ref_matches_eval_kind():
    from app.api.v1.eval_api import EvalRunRequest, _effective_dataset_ref

    assert _effective_dataset_ref(EvalRunRequest(kind="retrieval"), "retrieval") == "rag_qa.jsonl"
    assert _effective_dataset_ref(EvalRunRequest(kind="trajectory"), "trajectory") == "agent_tasks.jsonl"
    assert _effective_dataset_ref(EvalRunRequest(kind="safety"), "safety") == "safety_all.jsonl"
    assert _effective_dataset_ref(
        EvalRunRequest(kind="retrieval", dataset="custom.jsonl"), "retrieval"
    ) == "custom.jsonl"


@pytest.mark.asyncio
async def test_endpoints_503_without_store():
    from app.api.v1.eval_api import list_eval_runs
    from fastapi import HTTPException

    request = _FakeRequest(SimpleNamespace())  # 容器无 eval_runs
    with pytest.raises(HTTPException) as exc:
        await list_eval_runs(request=request, kind=None, limit=10, offset=0, _=None)
    assert exc.value.status_code == 503
