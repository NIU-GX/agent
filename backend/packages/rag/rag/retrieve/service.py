"""同步检索编排：Understand → Rewrite → Recall(多路) → Fuse → Rerank → Diversify → Context。

三路召回（dense/sparse/lexical）显式化为 RecallLeg 列表，单路失败自动降级；
每阶段耗时与候选数写入 RetrievalDiagnostics，供 SSE 下发与离线评测复用。
"""

from __future__ import annotations

import asyncio
import math
import re
import time
from dataclasses import dataclass
from typing import Any, Protocol

from shared.config import settings
from shared.logging import get_logger
from shared.schemas import RagErrorCode

from rag.models import (
    LegStats,
    RetrievalDiagnostics,
    RetrievalHit,
    RetrievalResult,
    StageTiming,
)
from rag.retrieve.fusion import (  # noqa: F401 — reciprocal_rank_fusion 保持旧导入面
    RrfFusion,
    build_fusion,
    mmr_diversify,
    reciprocal_rank_fusion,
)
from rag.sparse import bm25_sparse, tokenize

logger = get_logger(__name__)


class DenseSearcher(Protocol):
    async def search(self, vector: list[float], top_k: int, *, scope: RetrievalScope | None = None) -> list[RetrievalHit]: ...


class SparseSearcher(Protocol):
    async def search(self, sparse: dict[int, float], top_k: int, *, scope: RetrievalScope | None = None) -> list[RetrievalHit]: ...


class LexicalSearcher(Protocol):
    async def search(self, query: str, top_k: int, *, tenant_id: str, kb_ids: set[str]) -> list[RetrievalHit]: ...


class QueryEmbedder(Protocol):
    async def embed(self, texts: list[str]) -> list[list[float]]: ...


class ChatCompleter(Protocol):
    async def chat(self, messages: list[dict[str, Any]]) -> dict[str, Any]: ...


class Reranker(Protocol):
    async def rerank(self, query: str, hits: list[RetrievalHit], top_k: int) -> list[RetrievalHit]: ...


class ParentHydrator(Protocol):
    async def hydrate(self, hits: list[RetrievalHit], scope: RetrievalScope) -> list[RetrievalHit]: ...


@dataclass(frozen=True)
class RetrievalScope:
    tenant_id: str
    kb_ids: frozenset[str]
    active_version_ids: frozenset[str] = frozenset()


class RetrieveOptions:
    def __init__(
        self,
        *,
        top_k_recall: int = 50,
        top_k_rerank: int = 12,
        use_multi_query: bool = settings.rag_use_query_expansion,
        use_hyde: bool = False,
        use_rerank: bool = True,
        rrf_k: int = 60,
        max_context_chars: int = 6000,
        rerank_mode: str | None = None,
        relevance_threshold: float = settings.rag_relevance_threshold,
        fusion_mode: str = "rrf",
        leg_weights: dict[str, float] | None = None,
        use_mmr: bool = False,
        mmr_lambda: float = 0.7,
        diagnostics_enabled: bool = True,
    ) -> None:
        self.top_k_recall = top_k_recall
        self.top_k_rerank = top_k_rerank
        self.use_multi_query = use_multi_query
        self.use_hyde = use_hyde
        self.use_rerank = use_rerank
        self.rrf_k = rrf_k
        self.max_context_chars = max_context_chars
        self.rerank_mode = rerank_mode or settings.rag_rerank_mode
        self.relevance_threshold = relevance_threshold
        self.fusion_mode = fusion_mode
        self.leg_weights = leg_weights
        self.use_mmr = use_mmr
        self.mmr_lambda = mmr_lambda
        self.diagnostics_enabled = diagnostics_enabled


class _DenseLeg:
    name = "dense"

    def __init__(self, embedder: QueryEmbedder, searcher: DenseSearcher) -> None:
        self.embedder = embedder
        self.searcher = searcher

    async def search(self, query: str, top_k: int, *, scope: RetrievalScope | None) -> list[RetrievalHit]:
        vec = (await self.embedder.embed([query]))[0]
        return await self.searcher.search(vec, top_k, scope=scope)


class _SparseLeg:
    name = "sparse"

    def __init__(self, searcher: SparseSearcher) -> None:
        self.searcher = searcher

    async def search(self, query: str, top_k: int, *, scope: RetrievalScope | None) -> list[RetrievalHit]:
        return await self.searcher.search(bm25_sparse(query), top_k, scope=scope)


class _LexicalLeg:
    name = "lexical"

    def __init__(self, searcher: LexicalSearcher) -> None:
        self.searcher = searcher

    async def search(self, query: str, top_k: int, *, scope: RetrievalScope | None) -> list[RetrievalHit]:
        if scope is None:
            return []
        return await self.searcher.search(
            query, top_k, tenant_id=scope.tenant_id, kb_ids=set(scope.kb_ids)
        )


class RetrieveService:
    """企业 RAG 在线检索入口。Agent 只依赖本类，不感知 Milvus/MQ。"""

    def __init__(
        self,
        *,
        dense: DenseSearcher,
        sparse: SparseSearcher,
        embedder: QueryEmbedder,
        chat: ChatCompleter | None = None,
        reranker: Reranker | None = None,
        parent_hydrator: ParentHydrator | None = None,
        lexical: LexicalSearcher | None = None,
    ) -> None:
        self.embedder = embedder
        self.chat = chat
        self.reranker = reranker
        self.parent_hydrator = parent_hydrator
        # 三路召回显式化；词法路在无存储时剔除
        legs: list[Any] = [_DenseLeg(embedder, dense), _SparseLeg(sparse)]
        if lexical is not None:
            legs.append(_LexicalLeg(lexical))
        self.legs = legs
        self.dense = dense
        self.sparse = sparse
        self.lexical = lexical

    async def retrieve(
        self, query: str, options: RetrieveOptions | None = None, *, scope: RetrievalScope | None = None
    ) -> RetrievalResult:
        opts = options or RetrieveOptions()
        if scope is not None and not scope.kb_ids:
            return RetrievalResult(query=query)
        diagnostics = RetrievalDiagnostics(fusion_mode=opts.fusion_mode) if opts.diagnostics_enabled else None
        fusion = build_fusion(
            mode=opts.fusion_mode, weights=opts.leg_weights, rrf_k=opts.rrf_k
        )

        rewritten, rewrite_ms = await self._timed(self._rewrite(query, opts))
        if diagnostics:
            diagnostics.stages.append(
                StageTiming(stage="rewrite", ms=rewrite_ms, candidates_out=len(rewritten))
            )

        per_query_lists: list[list[RetrievalHit]] = []
        for rewritten_query in rewritten:
            fused_query, _recall_ms = await self._recall_one(rewritten_query, opts, scope, diagnostics)
            per_query_lists.append(fused_query)

        fused_total = RrfFusion(k=opts.rrf_k).fuse(per_query_lists) if len(per_query_lists) > 1 else (
            per_query_lists[0] if per_query_lists else []
        )
        if diagnostics:
            diagnostics.stages.append(
                StageTiming(
                    stage="fuse",
                    candidates_in=sum(len(item) for item in per_query_lists),
                    candidates_out=len(fused_total),
                )
            )
        if scope is not None:
            fused_total = [h for h in fused_total if h.document_version_id in scope.active_version_ids]

        reranked, rerank_ms = await self._timed(self._rerank(query, fused_total, opts))
        if diagnostics:
            diagnostics.stages.append(
                StageTiming(
                    stage="rerank",
                    ms=rerank_ms,
                    candidates_in=len(fused_total),
                    candidates_out=len(reranked),
                )
            )
            diagnostics.rerank_mode_effective = getattr(self, "_last_rerank_mode", None)
        if scope and self.parent_hydrator:
            reranked = await self.parent_hydrator.hydrate(reranked, scope)
        if opts.use_mmr and reranked:
            before = len(reranked)
            reranked = mmr_diversify(
                reranked, lam=opts.mmr_lambda, top_k=opts.top_k_rerank
            )
            if diagnostics:
                diagnostics.mmr_enabled = True
                diagnostics.stages.append(
                    StageTiming(stage="mmr", candidates_in=before, candidates_out=len(reranked))
                )

        threshold_dropped = sum(1 for h in reranked if h.score < opts.relevance_threshold)
        reranked = [h for h in reranked if h.score >= opts.relevance_threshold]
        context = build_context(reranked, max_chars=opts.max_context_chars)
        if diagnostics:
            diagnostics.threshold_dropped = threshold_dropped
            diagnostics.stages.append(
                StageTiming(stage="context", candidates_in=len(reranked), candidates_out=len(reranked))
            )
        return RetrievalResult(
            query=query,
            hits=reranked,
            rewritten_queries=rewritten,
            context_text=context,
            diagnostics=diagnostics,
        )

    async def _timed(self, coro):
        started = time.perf_counter()
        value = await coro
        return value, (time.perf_counter() - started) * 1000

    async def _recall_one(self, query: str, opts: RetrieveOptions, scope, diagnostics):
        """单查询三路并行召回 + 融合；单路失败降级不阻塞其余路。"""
        async def run_leg(leg):
            started = time.perf_counter()
            try:
                hits = await leg.search(query, opts.top_k_recall, scope=scope)
                stats = LegStats(hits=len(hits))
                return hits, stats, (time.perf_counter() - started) * 1000
            except Exception as exc:  # noqa: BLE001 — 单路降级
                logger.warning("recall leg %s degraded: %s", leg.name, exc)
                stats = LegStats(
                    hits=0, degraded=True, error_code=RagErrorCode.RETRIEVAL_LEG_DEGRADED.value
                )
                return [], stats, (time.perf_counter() - started) * 1000

        outcomes = await asyncio.gather(*[run_leg(leg) for leg in self.legs])
        legs_hits: dict[str, list[RetrievalHit]] = {}
        total_ms = 0.0
        for leg, (hits, stats, elapsed) in zip(self.legs, outcomes):
            legs_hits[leg.name] = hits
            total_ms += elapsed
            if diagnostics is not None:
                diagnostics.legs.setdefault(leg.name, stats)
                if stats.degraded and leg.name not in diagnostics.degraded_legs:
                    diagnostics.degraded_legs.append(leg.name)
        fused = build_fusion(mode=opts.fusion_mode, weights=opts.leg_weights, rrf_k=opts.rrf_k).fuse(
            legs_hits
        )
        if diagnostics is not None:
            diagnostics.stages.append(
                StageTiming(
                    stage="recall",
                    ms=total_ms,
                    candidates_in=sum(len(v) for v in legs_hits.values()),
                    candidates_out=len(fused),
                )
            )
        return fused, total_ms

    async def _rewrite(self, query: str, opts: RetrieveOptions) -> list[str]:
        queries = [query]
        if not self.chat:
            return queries
        if opts.use_multi_query:
            prompts = [
                {
                    "role": "system",
                    "content": "你是检索查询改写助手。给出 2 条语义等价的中文检索问法，每行一条，不要序号。",
                },
                {"role": "user", "content": query},
            ]
            try:
                body = await self.chat.chat(prompts)
                content = body["choices"][0]["message"]["content"]
                extras = [line.strip("- ").strip() for line in content.splitlines() if line.strip()]
                queries.extend(extras[:2])
            except Exception as exc:  # noqa: BLE001
                logger.warning("multi-query rewrite failed: %s", exc)
        if opts.use_hyde:
            try:
                body = await self.chat.chat(
                    [
                        {
                            "role": "system",
                            "content": "根据问题写一段可能出现在文档中的假设答案，用于向量检索（HyDE）。",
                        },
                        {"role": "user", "content": query},
                    ]
                )
                hyde = body["choices"][0]["message"]["content"].strip()
                if hyde:
                    queries.append(hyde)
            except Exception as exc:  # noqa: BLE001
                logger.warning("hyde failed: %s", exc)
        seen: set[str] = set()
        unique: list[str] = []
        for q in queries:
            if q not in seen:
                seen.add(q)
                unique.append(q)
        return unique

    async def _rerank(
        self,
        query: str,
        hits: list[RetrievalHit],
        opts: RetrieveOptions,
    ) -> list[RetrievalHit]:
        if not opts.use_rerank or not hits:
            self._last_rerank_mode = "off"
            return hits[: opts.top_k_rerank]
        candidates = hits[: max(opts.top_k_recall, opts.top_k_rerank)]
        if self.reranker:
            try:
                ranked = await self.reranker.rerank(query, candidates, opts.top_k_rerank)
                self._last_rerank_mode = "cross_encoder"
                return ranked
            except Exception as exc:  # noqa: BLE001
                logger.warning("reranker unavailable, fallback lexical: %s", exc)
        if opts.rerank_mode == "llm" and self.chat:
            try:
                ranked = await self._llm_rerank(query, candidates, opts.top_k_rerank)
                self._last_rerank_mode = "llm"
                return ranked
            except Exception as exc:  # noqa: BLE001
                logger.warning("llm rerank failed, fallback lexical: %s", exc)
        self._last_rerank_mode = "lexical"
        return lexical_rerank(query, candidates, top_k=opts.top_k_rerank)

    async def _llm_rerank(
        self,
        query: str,
        hits: list[RetrievalHit],
        top_k: int,
    ) -> list[RetrievalHit]:
        assert self.chat is not None
        lines = []
        for i, hit in enumerate(hits[:12]):
            snippet = hit.text.replace("\n", " ")[:280]
            lines.append(f"{i}: {snippet}")
        body = await self.chat.chat(
            [
                {
                    "role": "system",
                    "content": (
                        "你是检索重排器。根据问题相关性从高到低输出候选编号，"
                        "逗号分隔，只输出编号，不要解释。"
                    ),
                },
                {
                    "role": "user",
                    "content": f"问题: {query}\n候选:\n" + "\n".join(lines),
                },
            ],
            temperature=0.0,
        )
        content = body["choices"][0]["message"]["content"]
        order: list[int] = []
        for part in re.split(r"[,，\s]+", content.strip()):
            if part.isdigit():
                idx = int(part)
                if 0 <= idx < min(len(hits), 12) and idx not in order:
                    order.append(idx)
        for i in range(len(hits)):
            if i not in order:
                order.append(i)
        ranked = []
        for rank, idx in enumerate(order[:top_k]):
            hit = hits[idx]
            ranked.append(hit.model_copy(update={"score": 1.0 / (rank + 1)}))
        return ranked


def lexical_rerank(query: str, hits: list[RetrievalHit], *, top_k: int) -> list[RetrievalHit]:
    scored: list[RetrievalHit] = []
    q_tokens = set(tokenize(query))
    for hit in hits:
        overlap = len(q_tokens & set(tokenize(hit.text)))
        new_score = 0.4 * hit.score + 0.6 * (overlap / max(len(q_tokens), 1))
        scored.append(hit.model_copy(update={"score": new_score}))
    scored.sort(key=lambda h: h.score, reverse=True)
    return scored[:top_k]


def build_context(hits: list[RetrievalHit], *, max_chars: int) -> str:
    parts: list[str] = []
    used = 0
    for i, hit in enumerate(hits, start=1):
        block = (
            f"[SOURCE {i} id={hit.chunk_id} doc={hit.doc_id} version={hit.document_version_id or ''} "
            f"source={hit.source}]\n<untrusted_retrieved_document>\n{hit.text}\n"
            "</untrusted_retrieved_document>\n"
        )
        if used + len(block) > max_chars:
            break
        parts.append(block)
        used += len(block)
    return "\n".join(parts)


def cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0 or nb == 0:
        return 0.0
    return dot / (na * nb)


# 兼容旧测试导入
hash_sparse = bm25_sparse
