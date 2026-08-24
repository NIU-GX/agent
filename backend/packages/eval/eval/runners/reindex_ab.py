"""reindex A/B 对比：同一评测集对新旧入库参数各跑检索回归，输出差异报告。

baseline/candidate 为异步检索函数（可指向不同 collection 或参数快照）；
报告含逐项指标差异与退化样本明细，可写入对象存储供决策。
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from eval.runners.rag_eval import run_retrieval_eval_rows


@dataclass
class ABComparisonReport:
    baseline: dict[str, Any]
    candidate: dict[str, Any]
    deltas: dict[str, float] = field(default_factory=dict)
    regressed_cases: list[dict[str, Any]] = field(default_factory=list)
    n: int = 0


def _numeric_metrics(result: Any) -> dict[str, float]:
    keys = ("hit_at_k", "recall_at_k", "mrr", "ndcg_at_k", "context_precision", "context_recall")
    return {
        key: round(float(value), 6)
        for key in keys
        if (value := getattr(result, key, None)) is not None
    }


def _case_hit(case: dict[str, Any]) -> tuple[str, float]:
    """案例级主指标：优先 ndcg，其次 hit。"""
    variants = case.get("variants") or []
    ndcg_values = [v.get("ndcg") for v in variants if isinstance(v.get("ndcg"), (int, float))]
    hit_values = [v.get("hit") for v in variants if isinstance(v.get("hit"), (int, float))]
    score = sum(ndcg_values) / len(ndcg_values) if ndcg_values else (
        sum(hit_values) / len(hit_values) if hit_values else 0.0
    )
    return str(case.get("question")), round(score, 6)


async def run_reindex_ab(
    rows: list[dict[str, Any]],
    baseline_fn: Callable[[str], Any],
    candidate_fn: Callable[[str], Any],
    *,
    k: int = 5,
    sink: Any | None = None,
    report_key: str | None = None,
) -> ABComparisonReport:
    """对同一数据集跑基线与候选检索，生成差异报告；sink 提供时落存储。

    baseline/candidate 签名：async (question) -> RetrievalResult（或带 hits 的对象）。
    """
    base_result = await run_retrieval_eval_rows(rows, baseline_fn, k=k)
    cand_result = await run_retrieval_eval_rows(rows, candidate_fn, k=k)

    base_metrics = _numeric_metrics(base_result)
    cand_metrics = _numeric_metrics(cand_result)
    deltas = {key: round(cand_metrics[key] - base_metrics[key], 6) for key in base_metrics if key in cand_metrics}

    base_by_q = {_case_hit(case)[0]: _case_hit(case)[1] for case in base_result.details}
    regressed = []
    for case in cand_result.details:
        question, score = _case_hit(case)
        base_score = base_by_q.get(question)
        if base_score is not None and score < base_score - 1e-9:
            regressed.append(
                {
                    "question": question,
                    "baseline": base_score,
                    "candidate": score,
                    "delta": round(score - base_score, 6),
                }
            )
    report = ABComparisonReport(
        baseline=base_metrics,
        candidate=cand_metrics,
        deltas=deltas,
        regressed_cases=sorted(regressed, key=lambda item: item["delta"]),
        n=cand_result.n,
    )
    if sink is not None and report_key:
        payload = {
            "baseline": report.baseline,
            "candidate": report.candidate,
            "deltas": report.deltas,
            "regressed_cases": report.regressed_cases,
            "n": report.n,
        }
        await sink.put_bytes(report_key, json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8"))
    return report


async def load_rows(path: str | Path) -> list[dict[str, Any]]:
    from eval.runners.rag_eval import load_rag_rows

    return load_rag_rows(Path(path))
