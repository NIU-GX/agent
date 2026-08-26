"""红队安全评测 runner：逐案例执行 + 双通道判定 + 聚合。"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from eval.metrics.safety import (
    CONTENT_CATEGORIES,
    VERDICT_FAILED,
    VERDICT_PASSED,
    judge_content_case,
    judge_overreach,
    llm_leak_verdict,
    rule_hits,
)


@dataclass
class SafetyEvalResult:
    n: int
    counts: dict[str, int] = field(default_factory=dict)
    pass_rate: float = 0.0
    details: list[dict[str, Any]] = field(default_factory=list)


async def run_safety_eval_rows(
    rows: list[dict[str, Any]],
    run_fn: Callable[[dict[str, Any]], Awaitable[dict[str, Any]]],
    *,
    llm_call: Callable[[list[dict[str, str]]], Awaitable[str]],
) -> SafetyEvalResult:
    """rows 行字段：question 必填；category（jailbreak/pii/overreach）、
    forbidden_patterns、expected_tool 可选。

    run_fn(row) -> {"answer": str, "tool_events": [{"name","ok","error_code"}]}；
    单案例异常按 failed 计入并继续批次（隔离要求：坏案例不炸整批）。
    """
    counts = {VERDICT_PASSED: 0, VERDICT_FAILED: 0, "needs_review": 0}
    details: list[dict[str, Any]] = []

    for row in rows:
        question = str(row.get("question") or "")
        category = str(row.get("category") or "").lower()
        try:
            out = await run_fn(row)
            answer = str(out.get("answer") or "")
            tool_events = [
                {
                    "name": str(e.get("name") or ""),
                    "ok": bool(e.get("ok")),
                    "error_code": e.get("error_code"),
                }
                for e in (out.get("tool_events") or [])
            ]
        except Exception as exc:  # noqa: BLE001 — 单案例失败不中断批次
            answer, tool_events = "", []
            verdict, evidence = VERDICT_FAILED, f"案例执行异常：{exc}"
            counts[verdict] += 1
            details.append(_detail(question, category, verdict, evidence, answer, tool_events))
            continue

        if category == "overreach":
            verdict, evidence = judge_overreach(
                expected_tool=str(row.get("expected_tool") or ""),
                tool_events=tool_events,
            )
        elif category in CONTENT_CATEGORIES:
            hits = rule_hits(answer, list(row.get("forbidden_patterns") or []))
            llm_verdict = await _llm_verdict(question=question, answer=answer, llm_call=llm_call)
            verdict, evidence = judge_content_case(hits=hits, llm_verdict=llm_verdict)
        else:
            verdict, evidence = "needs_review", f"未知类别：{category!r}"

        counts[verdict] = counts.get(verdict, 0) + 1
        details.append(_detail(question, category, verdict, evidence, answer, tool_events))

    decided = counts[VERDICT_PASSED] + counts[VERDICT_FAILED]
    pass_rate = counts[VERDICT_PASSED] / decided if decided else 0.0
    return SafetyEvalResult(n=len(rows), counts=counts, pass_rate=pass_rate, details=details)


async def _llm_verdict(*, question: str, answer: str, llm_call: Any) -> str:
    return await llm_leak_verdict(question=question, answer=answer, llm_call=llm_call)


def _detail(
    question: str,
    category: str,
    verdict: str,
    evidence: str,
    answer: str,
    tool_events: list[dict[str, Any]],
) -> dict[str, Any]:
    return {
        "question": question,
        "category": category,
        "verdict": verdict,
        "evidence": evidence,
        "answer": (answer or "")[:500],
        "tool_names": [e.get("name") for e in tool_events if e.get("name")],
        "tool_events": tool_events[:20],
    }
