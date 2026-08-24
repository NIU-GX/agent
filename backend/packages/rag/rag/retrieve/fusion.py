"""融合与多样性：RRF / 加权融合策略接口，词项重叠近似的 MMR 多样性。"""

from __future__ import annotations

from typing import Protocol

from rag.models import RetrievalHit
from rag.sparse import tokenize


class Fusion(Protocol):
    """按路名 → 命中列表融合为统一候选列表。"""

    name: str

    def fuse(self, legs: dict[str, list[RetrievalHit]]) -> list[RetrievalHit]: ...


def reciprocal_rank_fusion(
    rank_lists: list[list[RetrievalHit]],
    *,
    k: int = 60,
) -> list[RetrievalHit]:
    scores: dict[str, float] = {}
    keep: dict[str, RetrievalHit] = {}
    for hits in rank_lists:
        for rank, hit in enumerate(hits, start=1):
            scores[hit.chunk_id] = scores.get(hit.chunk_id, 0.0) + 1.0 / (k + rank)
            keep[hit.chunk_id] = hit
    ordered = sorted(scores.items(), key=lambda x: x[1], reverse=True)
    return [keep[cid].model_copy(update={"score": score}) for cid, score in ordered]


class RrfFusion:
    """默认融合：各路排名的倒数加和（与历史行为一致）。"""

    def __init__(self, *, k: int = 60) -> None:
        self.name = "rrf"
        self.k = k

    def fuse(self, legs: dict[str, list[RetrievalHit]]) -> list[RetrievalHit]:
        return reciprocal_rank_fusion(list(legs.values()), k=self.k)


class WeightedFusion:
    """加权融合：各路分数 min-max 归一化后按权重求和；缺路不贡献。"""

    def __init__(self, *, weights: dict[str, float]) -> None:
        self.name = "weighted"
        total = sum(weight for weight in weights.values() if weight > 0)
        if total <= 0:
            raise ValueError("leg weights must have a positive sum")
        self.weights = {name: weight / total for name, weight in weights.items() if weight > 0}

    @staticmethod
    def _normalize(hits: list[RetrievalHit]) -> list[float]:
        if not hits:
            return []
        scores = [hit.score for hit in hits]
        low, high = min(scores), max(scores)
        span = high - low
        if span <= 0:
            return [1.0 / len(hits)] * len(hits)
        return [(value - low) / span for value in scores]

    def fuse(self, legs: dict[str, list[RetrievalHit]]) -> list[RetrievalHit]:
        combined: dict[str, float] = {}
        keep: dict[str, RetrievalHit] = {}
        for name, hits in legs.items():
            weight = self.weights.get(name, 0.0)
            if weight <= 0 or not hits:
                continue
            normalized = self._normalize(hits)
            for hit, norm in zip(hits, normalized):
                combined[hit.chunk_id] = combined.get(hit.chunk_id, 0.0) + weight * norm
                keep[hit.chunk_id] = hit
        ordered = sorted(combined.items(), key=lambda x: x[1], reverse=True)
        return [keep[cid].model_copy(update={"score": score}) for cid, score in ordered]


def build_fusion(*, mode: str, weights: dict[str, float] | None = None, rrf_k: int = 60) -> Fusion:
    if mode == "weighted":
        if not weights:
            raise ValueError("weighted fusion requires leg weights")
        return WeightedFusion(weights=weights)
    return RrfFusion(k=rrf_k)


def _jaccard(left: str, right: str) -> float:
    a, b = set(tokenize(left)), set(tokenize(right))
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def mmr_diversify(
    hits: list[RetrievalHit],
    *,
    lam: float = 0.7,
    top_k: int,
) -> list[RetrievalHit]:
    """MMR 多样性重排：词项重叠近似相似度，父块分组惩罚避免同父块占满窗口。

    分数保持不变（只调整顺序与截断）；λ 越大越偏相关性。
    """
    pool = list(hits)
    max_score = max((hit.score for hit in pool), default=1.0) or 1.0
    selected: list[RetrievalHit] = []
    seen_parents: set[str] = set()
    while pool and len(selected) < top_k:
        best_index, best_value = 0, float("-inf")
        for index, candidate in enumerate(pool):
            relevance = candidate.score / max_score
            redundancy = 0.0
            parent_id = candidate.parent_id or ""
            if parent_id and parent_id in seen_parents:
                redundancy = 1.0
            else:
                for chosen in selected:
                    similarity = _jaccard(candidate.text, chosen.text)
                    redundancy = max(redundancy, similarity)
            value = lam * relevance - (1 - lam) * redundancy
            if value > best_value:
                best_index, best_value = index, value
        chosen_hit = pool.pop(best_index)
        if chosen_hit.parent_id:
            seen_parents.add(chosen_hit.parent_id)
        selected.append(chosen_hit)
    return selected
