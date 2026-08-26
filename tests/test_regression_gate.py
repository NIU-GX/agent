"""回归门禁测试：对比纯函数、基线取代语义、端点直调。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

pytest.importorskip("aiosqlite")


def _record(kind: str, metrics: dict, details: list[dict] | None = None) -> dict:
    return {
        "id": "r-1",
        "kind": kind,
        "dataset_ref": "rag_qa.jsonl",
        "metrics": metrics,
        "details": details or [],
    }


class TestCompareRuns:
    def test_regressed_on_significant_drop(self):
        from eval.comparison import compare_runs

        base = _record("retrieval", {"hit_at_k": 0.95, "mrr": 0.9})
        target = _record("retrieval", {"hit_at_k": 0.85, "mrr": 0.9})
        report = compare_runs(base, target)
        assert report["verdict"] == "regressed"
        assert report["regressed_metrics"] == ["hit_at_k"]

    def test_tolerance_pass(self):
        from eval.comparison import compare_runs

        base = _record("generation", {"faithfulness": 0.90})
        target = _record("generation", {"faithfulness": 0.89})
        assert compare_runs(base, target)["verdict"] == "passed"

    def test_avg_steps_is_lower_better(self):
        from eval.comparison import compare_runs

        base = _record("trajectory", {"avg_steps": 2.0})
        target = _record("trajectory", {"avg_steps": 2.5})
        report = compare_runs(base, target)
        assert report["verdict"] == "regressed"
        # 步数下降是改善
        base2 = _record("trajectory", {"avg_steps": 2.5})
        target2 = _record("trajectory", {"avg_steps": 2.0})
        assert compare_runs(base2, target2)["verdict"] == "passed"

    def test_incompatible_kind_and_dataset(self):
        from eval.comparison import compare_runs

        with pytest.raises(ValueError, match="kind"):
            compare_runs(_record("retrieval", {}), _record("trajectory", {}))
        other_ds = _record("retrieval", {})
        other_ds["dataset_ref"] = "entity:xyz"
        with pytest.raises(ValueError, match="dataset_ref"):
            compare_runs(_record("retrieval", {}), other_ds)

    def test_case_pairing_detects_degradation(self):
        from eval.comparison import compare_runs

        base = _record(
            "trajectory",
            {},
            [
                {"question": "q1", "ok": True},
                {"question": "q2", "ok": True, "score": 0.9},
                {"question": "only_in_base", "ok": True},
            ],
        )
        target = _record(
            "trajectory",
            {},
            [
                {"question": "q1", "ok": False},                      # passed 翻转
                {"question": "q2", "ok": True, "score": 0.5},         # 分数劣化
                {"question": "only_in_target", "ok": True},
            ],
        )
        report = compare_runs(base, target)
        pairs = report["case_pairs"]
        assert pairs["matched"] == 2
        assert pairs["degraded_count"] == 2
        assert pairs["unpaired_base"] == 1 and pairs["unpaired_target"] == 1
        assert {d["question"] for d in pairs["degraded"]} == {"q1", "q2"}


@pytest.mark.asyncio
async def test_baseline_replace_semantics():
    from shared.db import Database
    from shared.eval_run_store import EvalRunStore

    db = Database(dsn="sqlite+aiosqlite:///:memory:")
    await db.create_tables()
    store = EvalRunStore(db)

    a = await store.create_run(kind="retrieval")
    b = await store.create_run(kind="retrieval")
    c = await store.create_run(kind="trajectory")

    first = await store.set_baseline(str(a["id"]))
    assert first is not None and first["is_baseline"] is True
    await store.set_baseline(str(b["id"]))
    current = await store.get_baseline("retrieval")
    assert current is not None and current["id"] == b["id"]
    replaced = await store.get_run(str(a["id"]))
    assert replaced is not None and replaced["is_baseline"] is False
    # kind 隔离
    await store.set_baseline(str(c["id"]))
    assert (await store.get_baseline("retrieval"))["id"] == b["id"]
    assert await store.get_baseline("generation") is None


@pytest.mark.asyncio
async def test_compare_endpoint_and_baseline_routes():
    from fastapi import HTTPException

    from app.api.v1.eval_api import (
        compare_eval_runs,
        get_eval_baseline,
        mark_eval_baseline,
    )
    from shared.db import Database
    from shared.eval_run_store import EvalRunStore

    db = Database(dsn="sqlite+aiosqlite:///:memory:")
    await db.create_tables()
    store = EvalRunStore(db)
    request = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(container=SimpleNamespace(eval_runs=store)))
    )

    run_a = await store.create_run(
        kind="retrieval", dataset_ref="rag_qa.jsonl", metrics={"hit_at_k": 0.95}
    )
    run_b = await store.create_run(
        kind="retrieval", dataset_ref="rag_qa.jsonl", metrics={"hit_at_k": 0.85}
    )

    marked = await mark_eval_baseline(run_id=str(run_a["id"]), request=request, _=None)
    assert marked["baseline"]["is_baseline"] is True
    got = await get_eval_baseline(request=request, kind="retrieval", _=None)
    assert got["baseline"]["id"] == run_a["id"]

    report = await compare_eval_runs(
        request=request, base=str(run_a["id"]), target=str(run_b["id"]), tolerance=0.02, _=None
    )
    assert report["verdict"] == "regressed"

    # kind 不一致 → 409
    run_t = await store.create_run(kind="trajectory", dataset_ref="agent_tasks.jsonl")
    with pytest.raises(HTTPException) as exc:
        await compare_eval_runs(
            request=request, base=str(run_a["id"]), target=str(run_t["id"]), tolerance=0.02, _=None
        )
    assert exc.value.status_code == 409
