"""Eval Loop 测试：数据集扩展、nDCG/context 指标、badcase 归集回流、A/B 对比。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from eval.runners.rag_eval import load_rag_rows, run_retrieval_eval_rows
from eval.runners.reindex_ab import run_reindex_ab
from eval.thresholds import check_thresholds


class _Hit:
    def __init__(self, doc_id: str, chunk_id: str = "", metadata: dict | None = None) -> None:
        self.doc_id = doc_id
        self.chunk_id = chunk_id
        self.metadata = metadata or {}


class _Result:
    def __init__(self, hits) -> None:
        self.hits = hits


def _write_dataset(tmp_path: Path, rows: list[dict]) -> Path:
    path = tmp_path / "ds.jsonl"
    path.write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in rows), encoding="utf-8"
    )
    return path


@pytest.mark.asyncio
async def test_dataset_extension_golden_chunks_and_variants(tmp_path):
    dataset = _write_dataset(
        tmp_path,
        [
            {
                "question": "如何安装？",
                "golden_chunks": ["安装 > 环境要求"],
                "query_variants": ["安装步骤是什么？"],
            },
            {"question": "旧格式问题", "golden_doc_ids": ["doc_legacy"]},
        ],
    )
    rows = load_rag_rows(dataset)
    assert len(rows) == 2

    async def retrieve(q: str) -> _Result:
        if "安装" in q:
            return _Result([_Hit("doc_a", chunk_id="c1", metadata={"heading_path": "安装 > 环境要求"})])
        return _Result([_Hit("doc_legacy")])

    result = await run_retrieval_eval_rows(rows, retrieve)
    # 两个变体都计入 nDCG；chunk 级指标在 golden_chunks 行上计算
    assert result.n == 3  # 2 变体 + 1 旧行
    assert result.ndcg_at_k is not None and result.ndcg_at_k > 0
    assert result.context_recall is not None and result.context_recall > 0
    assert result.context_precision is not None


@pytest.mark.asyncio
async def test_loader_reports_missing_question_with_line_number(tmp_path):
    path = tmp_path / "bad.jsonl"
    path.write_text('{"question": "ok"}\n{"golden_doc_ids": ["x"]}\n', encoding="utf-8")
    with pytest.raises(ValueError, match="line 2"):
        load_rag_rows(path)


def test_threshold_gate_supports_new_metric_names():
    failures = check_thresholds(
        {"ndcg_at_k": 0.6, "context_recall": 0.5},
        {"ndcg_at_k": 0.75, "context_recall": 0.7},
    )
    assert len(failures) == 2 and all("<" in item for item in failures)
    assert check_thresholds({"hit_at_k": 1.0}, {"hit_at_k": 0.8}) == []


@pytest.mark.asyncio
async def test_reindex_ab_report_contains_deltas_and_regressions(tmp_path):
    rows = [
        {"question": "q1", "golden_doc_ids": ["d1"]},
        {"question": "q2", "golden_doc_ids": ["d2"]},
    ]

    class _H:
        def __init__(self, doc_id: str, score: float) -> None:
            self.doc_id = doc_id
            self.score = score

    class _R:
        def __init__(self, hits) -> None:
            self.hits = hits

    async def baseline(q: str) -> _R:
        # 基线：全部命中
        return _R([_H(f"d{q[-1]}", 0.9)])

    async def candidate(q: str) -> _R:
        # 候选参数让 q1 退化、其余保持命中
        return _R([_H("wrong", 0.9)]) if q == "q1" else _R([_H(f"d{q[-1]}", 0.8)])

    sink_calls: dict[str, bytes] = {}

    class _Sink:
        async def put_bytes(self, key: str, data: bytes, content_type: str = "") -> None:
            sink_calls[key] = data

    report = await run_reindex_ab(
        rows,
        baseline,
        candidate,
        sink=_Sink(),
        report_key="reports/ab.json",
    )
    assert report.baseline["hit_at_k"] == 1.0 and report.candidate["hit_at_k"] == 0.5
    assert report.deltas["hit_at_k"] < 0
    assert any(case["question"] == "q1" for case in report.regressed_cases)
    saved = json.loads(sink_calls["reports/ab.json"])
    assert saved["regressed_cases"][0]["baseline"] == 1.0


@pytest.mark.asyncio
async def test_badcase_store_dedup_feedback_and_annotation_flow():
    pytest.importorskip("aiosqlite")
    from shared.db import Database
    from shared.eval_case_store import EvalCaseStore

    db = Database(dsn="sqlite+aiosqlite:///:memory:")
    await db.create_tables()
    store = EvalCaseStore(db)

    first = await store.add_candidate(
        tenant_id="t1",
        kb_id="kb1",
        question="为什么检索不到结果？",
        source="feedback",
        reason="user thumbs-down",
        trace_id="trace-9",
    )
    assert first is not None and first["status"] == "pending"

    duplicate = await store.add_candidate(
        tenant_id="t1",
        kb_id="kb1",
        question="为什么检索不到结果?",  # 大小写/空白归一后同题
        source="low_score",
    )
    assert duplicate is None  # 去重窗口内不重复

    pending = await store.list_cases(status="pending")
    case_id = pending[0]["id"]

    approved = await store.review_case(
        case_id, approve=True, golden_chunks=["安装 > 环境要求"], reviewed_by="alice"
    )
    assert approved["status"] == "approved"
    assert approved["trace_id"] == "trace-9"  # 溯源保留

    dataset_rows = await store.approved_dataset_rows()
    assert dataset_rows and dataset_rows[0]["provenance"]["reviewed_by"] == "alice"
    assert dataset_rows[0]["golden_chunks"] == ["安装 > 环境要求"]
    await db.aclose()
