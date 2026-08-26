"""评测运行对比与回归判定：纯函数，API 端点与 live gate 脚本共用。

判定哲学：LLM 输出存在天然波动，单案例抖动不应拦截发布——只有聚合指标
沿不利方向变化超过容差才判回归；逐案例配对仅作证据输出。
"""

from __future__ import annotations

from typing import Any

#: 低优指标（数值越大越差）
LOWER_IS_BETTER = {"avg_steps"}

#: 不参与回归判定的键（计数/元数据）
NON_SCORE_KEYS = {
    "n",
    "case_count",
    "duration_ms",
    "engine",
    "kind",
    "run_id",
    "status",
    "trigger",
}


def _adverse_delta(key: str, delta: float) -> float:
    """不利方向上的变化量（正值 = 劣化）。"""
    if key in LOWER_IS_BETTER:
        return delta
    return -delta


def _passed(case: dict[str, Any]) -> bool | None:
    """案例通过语义：兼容落库后的 passed 与 runner 原始的 ok。"""
    value = case.get("passed")
    if value is None:
        value = case.get("ok")
    return value if isinstance(value, bool) else None


def metric_deltas(
    base_metrics: dict[str, Any], target_metrics: dict[str, Any]
) -> dict[str, float]:
    """共有数值指标的差值（target - base）。"""
    out: dict[str, float] = {}
    for key, base_val in base_metrics.items():
        if key in NON_SCORE_KEYS:
            continue
        tgt_val = target_metrics.get(key)
        if isinstance(base_val, (int, float)) and isinstance(tgt_val, (int, float)):
            out[key] = float(tgt_val) - float(base_val)
    return out


def compare_runs(
    base_record: dict[str, Any],
    target_record: dict[str, Any],
    *,
    tolerance: float = 0.02,
) -> dict[str, Any]:
    """对比两次持久化运行；kind 或 dataset_ref 不同抛 ValueError（不可比）。"""
    if base_record.get("kind") != target_record.get("kind"):
        raise ValueError(
            f"kind mismatch: {base_record.get('kind')} vs {target_record.get('kind')}"
        )
    if base_record.get("dataset_ref") != target_record.get("dataset_ref"):
        raise ValueError(
            "dataset_ref mismatch: "
            f"{base_record.get('dataset_ref')} vs {target_record.get('dataset_ref')}"
        )

    deltas = metric_deltas(base_record.get("metrics") or {}, target_record.get("metrics") or {})
    regressed_metrics = sorted(
        key
        for key, delta in deltas.items()
        if _adverse_delta(key, delta) > float(tolerance)
    )

    base_cases = {
        str(d.get("question") or ""): d for d in (base_record.get("details") or [])
    }
    target_cases = {
        str(d.get("question") or ""): d for d in (target_record.get("details") or [])
    }
    degraded: list[dict[str, Any]] = []
    matched = 0
    for question, base_case in base_cases.items():
        target_case = target_cases.get(question)
        if target_case is None:
            continue
        matched += 1
        base_passed = _passed(base_case)
        is_degraded = base_passed is True and _passed(target_case) is False
        base_score = base_case.get("score")
        target_score = target_case.get("score")
        if (
            not is_degraded
            and isinstance(base_score, (int, float))
            and isinstance(target_score, (int, float))
            and float(base_score) - float(target_score) > float(tolerance)
        ):
            is_degraded = True
        if is_degraded:
            degraded.append(
                {
                    "question": question,
                    "base": {"passed": base_passed, "score": base_score},
                    "target": {"passed": target_case.get("passed"), "score": target_score},
                }
            )

    return {
        "base_id": base_record.get("id"),
        "target_id": target_record.get("id"),
        "kind": base_record.get("kind"),
        "dataset_ref": base_record.get("dataset_ref"),
        "tolerance": float(tolerance),
        "metric_deltas": deltas,
        "regressed_metrics": regressed_metrics,
        "verdict": "regressed" if regressed_metrics else "passed",
        "case_pairs": {
            "matched": matched,
            "unpaired_base": len(base_cases) - matched,
            "unpaired_target": len(target_cases) - matched,
            "degraded": degraded[:50],
            "degraded_count": len(degraded),
        },
    }
