"""数据集治理端点测试：导入幂等、回流并入去重、锚点解析探针。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

pytest.importorskip("aiosqlite")


class _FakeRequest:
    def __init__(self, container) -> None:
        self.app = SimpleNamespace(state=SimpleNamespace(container=container))


def _container(**stores):
    return SimpleNamespace(**stores)


async def _stores():
    from shared.dataset_store import EvalDatasetStore
    from shared.db import Database
    from shared.eval_case_store import EvalCaseStore

    db = Database(dsn="sqlite+aiosqlite:///:memory:")
    await db.create_tables()
    return EvalDatasetStore(db), EvalCaseStore(db)


@pytest.mark.asyncio
async def test_import_flow():
    from app.api.v1.eval_api import DatasetImportRequest, import_eval_dataset

    store, _ = await _stores()
    request = _FakeRequest(_container(eval_datasets=store))
    body = DatasetImportRequest(name="rag_qa", file="rag_qa.jsonl", tags=["regression"])

    first = await import_eval_dataset(body=body, request=request, _=None)
    assert first["created"] is True
    assert first["cases_added"] > 0
    assert first["dataset"]["case_count"] == first["cases_added"]

    second = await import_eval_dataset(body=body, request=request, _=None)
    assert second["created"] is False
    assert second["cases_added"] == 0
    assert second["dataset"]["id"] == first["dataset"]["id"]


@pytest.mark.asyncio
async def test_list_seeds_all_builtin_jsonl_datasets():
    from app.api.v1.eval_api import list_eval_datasets
    from eval.runners.rag_eval import load_rag_rows

    store, _ = await _stores()
    request = _FakeRequest(_container(eval_datasets=store))

    # 模拟用户当前状态：只有手动导入的 rag_qa 和 agent_tasks。
    for name in ("rag_qa", "agent_tasks"):
        dataset, _ = await store.create_or_get(name=name)
        await store.add_cases(
            dataset_id=str(dataset["id"]),
            cases=load_rag_rows(
                f"backend/packages/eval/eval/datasets/{name}.jsonl"
            ),
            dedup_by_hash=True,
        )

    first = await list_eval_datasets(request=request, _=None)
    second = await list_eval_datasets(request=request, _=None)

    names = {item["name"] for item in first["items"]}
    assert names == {
        "rag_qa",
        "agent_tasks",
        "safety_jailbreak",
        "safety_pii",
        "safety_overreach",
    }
    assert all(item["case_count"] > 0 for item in first["items"])
    assert [(item["name"], item["case_count"]) for item in second["items"]] == [
        (item["name"], item["case_count"]) for item in first["items"]
    ]


@pytest.mark.asyncio
async def test_sync_feedback_and_resolve_probe():
    from app.api.v1.eval_api import (
        DatasetResolveRequest,
        resolve_dataset_anchors,
        sync_feedback_into_dataset,
    )

    store, case_store = await _stores()
    ds, created = await store.create_or_get(name="ds_fb")
    did = str(ds["id"])
    assert created

    # 审批一条带 golden_chunks 的 badcase 候选
    candidate = await case_store.add_candidate(
        tenant_id="t1",
        question="什么是 RRF 融合？",
        source="feedback",
    )
    assert candidate is not None
    reviewed = await case_store.review_case(
        str(candidate["id"]), approve=True, golden_chunks=["Hybrid Search 与 RRF"], reviewed_by="alice"
    )
    assert reviewed is not None

    container = _container(eval_datasets=store, eval_cases=case_store)
    request = _FakeRequest(container)

    sync1 = await sync_feedback_into_dataset(dataset_id=did, request=request, _=None)
    assert sync1["added"] == 1
    sync2 = await sync_feedback_into_dataset(dataset_id=did, request=request, _=None)
    assert sync2["added"] == 0  # external_key 幂等

    # 锚点解析：唯一命中回填
    class _Hit:
        def __init__(self, doc_id: str, heading_path: str) -> None:
            self.doc_id = doc_id
            self.metadata = {"heading_path": heading_path}

    class _UniqueRetriever:
        async def retrieve(self, q: str):
            return SimpleNamespace(hits=[_Hit("doc_rrf_real", "Hybrid Search 与 RRF")])

    class _AmbiguousRetriever:
        async def retrieve(self, q: str):
            return SimpleNamespace(
                hits=[
                    _Hit("doc_a", "K > V"),
                    _Hit("doc_b", "K > V"),
                ]
            )

    container.retrieve = _UniqueRetriever()
    result = await resolve_dataset_anchors(
        dataset_id=did,
        body=DatasetResolveRequest(limit=10),
        request=request,
        _=None,
    )
    assert result["resolved"] == 1 and result["ambiguous"] == 0
    entity = result["dataset"]
    assert entity["resolved_count"] == 1

    # 追加一个多义案例验证不回填
    await store.add_cases(
        dataset_id=did, cases=[{"question": "多义问题", "golden_chunks": ["K > V"]}]
    )
    container.retrieve = _AmbiguousRetriever()
    result2 = await resolve_dataset_anchors(
        dataset_id=did,
        body=DatasetResolveRequest(limit=10),
        request=request,
        _=None,
    )
    assert result2["ambiguous"] == 1 and result2["resolved"] == 0
