"""生成质量评测：faithfulness + relevancy。"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


@dataclass
class GenerationEvalResult:
    faithfulness: float
    relevancy: float
    n: int
    details: list[dict[str, Any]]


async def run_generation_eval(
    dataset_path: str | Path,
    retrieve_fn: Callable[[str], Awaitable[Any]],
    run_fn: Callable[[dict[str, Any], str], Awaitable[str]],
    judge_fn: Callable[..., Awaitable[tuple[float, float]]],
) -> GenerationEvalResult:
    """dataset JSONL: question (+ optional golden fields).

    retrieve_fn(question) -> object with context_text
    run_fn(row, context) -> answer
    judge_fn(question=, answer=, context=) -> (faithfulness, relevancy)
    """
    path = Path(dataset_path)
    rows = [
        json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]
    return await run_generation_eval_rows(rows, retrieve_fn, run_fn, judge_fn)


async def run_generation_eval_rows(
    rows: list[dict[str, Any]],
    retrieve_fn: Callable[[str], Awaitable[Any]],
    run_fn: Callable[[dict[str, Any], str], Awaitable[str]],
    judge_fn: Callable[..., Awaitable[tuple[float, float]]],
    *,
    max_concurrency: int = 4,
) -> GenerationEvalResult:
    """按行评测（供 DB 数据集实体复用）；行级并发。"""
    semaphore = asyncio.Semaphore(max(1, int(max_concurrency)))
    progressed = 0

    async def eval_row(row: dict[str, Any]):
        nonlocal progressed
        q = str(row["question"])
        async with semaphore:
            retrieved = await retrieve_fn(q)
            context = getattr(retrieved, "context_text", None)
            if context is None and isinstance(retrieved, dict):
                context = retrieved.get("context_text") or ""
            context = str(context or "")
            answer = await run_fn(row, context)
            faith, rel = await judge_fn(question=q, answer=answer, context=context)
        progressed += 1
        if progressed % 3 == 0 or progressed == len(rows):
            logger.info("generation eval progress: %d/%d", progressed, len(rows))
        return q, context, answer, float(faith), float(rel)

    outcomes = await asyncio.gather(*(eval_row(row) for row in rows))

    faith_sum = 0.0
    rel_sum = 0.0
    details: list[dict[str, Any]] = []
    for q, _context, answer, faith, rel in outcomes:
        faith_sum += float(faith)
        rel_sum += float(rel)
        details.append(
            {
                "question": q,
                "faithfulness": float(faith),
                "relevancy": float(rel),
                "answer": (answer or "")[:500],
            }
        )

    n = max(len(rows), 1)
    return GenerationEvalResult(
        faithfulness=faith_sum / n,
        relevancy=rel_sum / n,
        n=len(rows),
        details=details,
    )
