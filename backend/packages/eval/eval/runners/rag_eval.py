"""检索评测：Hit@k / Recall@k / MRR + nDCG@k 与 chunk 级 context precision/recall。

数据集 JSONL 行字段（向后兼容）：
- question: str                       必填
- golden_doc_ids: list[str]           doc 级标注（旧格式）
- golden_chunks: list[str]            chunk 级标注（新增，可选；chunk_id 或 heading_path）
- query_variants: list[str]           同题多问法变体（新增，可选；逐变体评测后取均值）

缺新字段时按旧规则执行；行缺失必填字段时报错并定位到具体行号。
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


def _hit_field(hit: Any, name: str) -> Any:
    if hasattr(hit, name):
        return getattr(hit, name)
    if isinstance(hit, dict):
        return hit.get(name)
    return None


def load_rag_rows(path: str | Path) -> list[dict[str, Any]]:
    """加载并校验数据集；错误信息定位到具体行号。"""
    rows: list[dict[str, Any]] = []
    for line_no, line in enumerate(
        Path(path).read_text(encoding="utf-8").splitlines(), start=1
    ):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"dataset line {line_no}: invalid JSON ({exc})") from exc
        if not isinstance(row, dict) or not str(row.get("question") or "").strip():
            raise ValueError(f"dataset line {line_no}: missing required field 'question'")
        rows.append(row)
    return rows


def _row_variants(row: dict[str, Any]) -> list[str]:
    variants = [str(v) for v in (row.get("query_variants") or []) if str(v).strip()]
    return [str(row["question"]), *variants]


@dataclass
class RetrievalEvalResult:
    hit_at_k: float
    recall_at_k: float
    mrr: float
    n: int
    details: list[dict[str, Any]]
    ndcg_at_k: float | None = None
    context_precision: float | None = None
    context_recall: float | None = None


async def run_retrieval_eval(
    dataset_path: str | Path,
    retrieve_fn: Callable[[str], Awaitable[Any]],
    *,
    k: int = 5,
) -> RetrievalEvalResult:
    return await run_retrieval_eval_rows(load_rag_rows(Path(dataset_path)), retrieve_fn, k=k)


async def run_retrieval_eval_rows(
    rows: list[dict[str, Any]],
    retrieve_fn: Callable[[str], Awaitable[Any]],
    *,
    k: int = 5,
    max_concurrency: int = 4,
) -> RetrievalEvalResult:
    """行级并发评测（live 检索含 LLM 改写/重排，串行会放大总时长数倍）。"""

    hits_total = 0
    variant_count = 0
    recall_sum = 0.0
    mrr_sum = 0.0
    ndcg_sum = 0.0
    ndcg_rows = 0
    ctx_precision_sum = 0.0
    ctx_recall_sum = 0.0
    ctx_rows = 0
    details: list[dict[str, Any]] = []

    def golden_sets(row: dict[str, Any]) -> tuple[set[str], set[str]]:
        docs = set(row.get("golden_doc_ids") or [])
        chunks = {str(c) for c in (row.get("golden_chunks") or [])}
        return docs, chunks

    async def eval_variant(question: str) -> dict[str, Any]:
        result = await retrieve_fn(question)
        raw_hits = list(getattr(result, "hits", None) or (result if isinstance(result, list) else []))
        got_docs = [str(_hit_field(h, "doc_id") or "") for h in raw_hits][:k]
        got_chunks = [str(_hit_field(h, "chunk_id") or "") for h in raw_hits][:k]
        got_headings = [
            str(((_hit_field(h, "metadata") or {}) or {}).get("heading_path") or "")
            for h in raw_hits[:k]
        ]
        return {"docs": got_docs, "chunks": got_chunks, "headings": got_headings}

    semaphore = asyncio.Semaphore(max(1, int(max_concurrency)))
    progressed = 0

    async def eval_row(row: dict[str, Any]):
        nonlocal progressed
        async with semaphore:
            variants = await _eval_variants(row, eval_variant)
        progressed += 1
        if progressed % 5 == 0 or progressed == len(rows):
            logger.info("retrieval eval progress: %d/%d", progressed, len(rows))
        return row, *golden_sets(row), variants

    outcomes = await asyncio.gather(*(eval_row(row) for row in rows))

    for row, golden_docs, golden_chunks, variants in outcomes:
        row_metrics: list[tuple[float, float, float, float]] = []
        per_variant: list[dict[str, Any]] = []

        for question, outcome in zip(_row_variants(row), variants):
            hit = 1.0 if golden_docs & set(outcome["docs"]) else 0.0
            inter = len(golden_docs & set(outcome["docs"]))
            recall = inter / max(len(golden_docs), 1)
            rr = 0.0
            for idx, doc_id in enumerate(outcome["docs"], start=1):
                if doc_id in golden_docs:
                    rr = 1.0 / idx
                    break
            # chunk 级：chunk_id 与 heading_path 任一命中均计入（过滤空占位）
            retrieved_pool = {c for c in outcome["chunks"] if c} | {
                h for h in outcome["headings"] if h
            }
            if golden_chunks:
                matched = len(golden_chunks & retrieved_pool)
                precision = matched / max(len(retrieved_pool), 1)
                chunk_recall = matched / max(len(golden_chunks), 1)
            else:
                precision = chunk_recall = -1.0
            gains = [1.0 if d in golden_docs else 0.0 for d in outcome["docs"]]
            ndcg = _ndcg(gains, k)
            row_metrics.append((hit, recall, rr, ndcg))
            per_variant.append(
                {
                    "question": question,
                    "hit": hit,
                    "ndcg": ndcg,
                    "context_precision": precision,
                    "context_recall": chunk_recall,
                    "got_ids": outcome["docs"],
                    "golden_doc_ids": sorted(golden_docs),
                }
            )

        if not row_metrics:
            continue
        hits_total += sum(m[0] for m in row_metrics)
        recall_sum += sum(m[1] for m in row_metrics)
        mrr_sum += sum(m[2] for m in row_metrics)
        ndcg_sum += sum(m[3] for m in row_metrics)
        ndcg_rows += len(row_metrics)
        variant_count += len(row_metrics)
        cp_values = [item["context_precision"] for item in per_variant if item["context_precision"] >= 0]
        cr_values = [item["context_recall"] for item in per_variant if item["context_recall"] >= 0]
        if cp_values and cr_values:
            ctx_precision_sum += sum(cp_values) / len(cp_values)
            ctx_recall_sum += sum(cr_values) / len(cr_values)
            ctx_rows += 1
        details.append(
            {
                "question": str(row.get("question")),
                "variants": per_variant,
                "hit": round(sum(m[0] for m in row_metrics) / len(row_metrics), 4),
                "got_ids": per_variant[0]["got_ids"],
                "golden_doc_ids": sorted(golden_docs),
            }
        )

    n = max(variant_count, 1)
    return RetrievalEvalResult(
        hit_at_k=hits_total / n,
        recall_at_k=recall_sum / n,
        mrr=mrr_sum / n,
        n=variant_count,
        details=details,
        ndcg_at_k=round(ndcg_sum / max(ndcg_rows, 1), 6) if ndcg_rows else None,
        context_precision=round(ctx_precision_sum / ctx_rows, 6) if ctx_rows else None,
        context_recall=round(ctx_recall_sum / ctx_rows, 6) if ctx_rows else None,
    )


async def _eval_variants(row: dict[str, Any], eval_variant) -> list[dict[str, Any]]:
    """顺序评测各问法变体（retrieve_fn 可能触发真实检索，避免并发压力）。"""
    outcomes = []
    for question in _row_variants(row):
        outcomes.append(await eval_variant(question))
    return outcomes


def _ndcg(gains: list[float], k: int) -> float:
    """二值相关增益的 nDCG@k。"""

    def dcg(values: list[float]) -> float:
        return sum(rel / math.log2(idx + 2) for idx, rel in enumerate(values[:k]))

    ideal = sorted(gains, reverse=True)
    denominator = dcg(ideal)
    if denominator <= 0:
        return 0.0
    return dcg(gains) / denominator
