"""检索增强测试：三路降级、融合策略、MMR、diagnostics 完整性。"""

from __future__ import annotations

import pytest
from rag.models import RetrievalDiagnostics, RetrievalHit
from rag.retrieve.fusion import WeightedFusion, mmr_diversify
from rag.retrieve.service import RetrieveOptions, RetrieveService


class _Embedder:
    async def embed(self, texts):
        return [[1.0, 0.0] for _ in texts]


def _hit(cid: str, score: float, parent: str | None = None, text: str = "内容") -> RetrievalHit:
    return RetrievalHit(chunk_id=cid, doc_id="d", text=text, score=score, parent_id=parent)


class _Ok:
    def __init__(self, hits) -> None:
        self.hits = hits

    async def search(self, *args, **kwargs):
        return list(self.hits)


class _Boom:
    async def search(self, *args, **kwargs):
        raise RuntimeError("opensearch down")


@pytest.mark.asyncio
async def test_lexical_leg_degrades_without_failing_retrieval():
    from rag.retrieve.service import RetrievalScope

    dense_hit = _hit("d1", 0.9)
    dense_hit.document_version_id = "v1"
    service = RetrieveService(
        dense=_Ok([dense_hit]),
        sparse=_Ok([]),
        lexical=_Boom(),
        embedder=_Embedder(),
    )
    scope = RetrievalScope(
        tenant_id="t1", kb_ids=frozenset({"kb1"}), active_version_ids=frozenset({"v1"})
    )
    result = await service.retrieve(
        "问题",
        RetrieveOptions(use_rerank=False, relevance_threshold=0.0),
        scope=scope,
    )
    assert [h.chunk_id for h in result.hits] == ["d1"]
    diag = result.diagnostics
    assert diag is not None
    assert diag.legs["lexical"].degraded is True
    assert "lexical" in diag.degraded_legs
    assert diag.legs["dense"].degraded is False


@pytest.mark.asyncio
async def test_diagnostics_contains_all_spec_fields():
    service = RetrieveService(
        dense=_Ok([_hit("a", 0.8), _hit("b", 0.6)]),
        sparse=_Ok([_hit("a", 1.0)]),
        embedder=_Embedder(),
    )
    result = await service.retrieve("问题", RetrieveOptions(use_rerank=False))
    diag = result.diagnostics
    assert isinstance(diag, RetrievalDiagnostics)
    stage_names = {s.stage for s in diag.stages}
    assert {"rewrite", "recall", "fuse", "context"} <= stage_names
    assert set(diag.legs) == {"dense", "sparse"}
    assert diag.fusion_mode == "rrf"


def test_weighted_fusion_normalizes_and_applies_weights():
    fusion = WeightedFusion(weights={"dense": 3.0, "sparse": 1.0})
    fused = fusion.fuse(
        {
            "dense": [_hit("d-only", 10.0), _hit("both", 5.0)],
            "sparse": [_hit("s-only", 2.0), _hit("both", 1.0)],
        }
    )
    ids = [h.chunk_id for h in fused]
    assert set(ids) == {"d-only", "both", "s-only"}
    scores = {h.chunk_id: h.score for h in fused}
    # dense 归一化后 d-only=1.0 权重 0.75 → 高于 both 的稀疏路贡献
    assert scores["d-only"] > scores["both"]


def test_mmr_spreads_across_parents_and_off_keeps_order():
    hits = [
        _hit(f"p{i}-c", 1.0 - i * 0.01, parent=f"p{i}", text="同一父块的相似文本") for i in range(5)
    ]
    diversified = mmr_diversify(hits, lam=0.7, top_k=3)
    parents = [h.parent_id for h in diversified]
    assert len(set(parents)) == 3  # 分散到不同父块

    # λ=1 时退化为按相关性排序
    by_rel = mmr_diversify(hits[:2], lam=1.0, top_k=2)
    assert [h.chunk_id for h in by_rel] == ["p0-c", "p1-c"]


@pytest.mark.asyncio
async def test_options_default_off_matches_legacy_behavior():
    """MMR/weighted/diagnostics 关闭时不改变既有行为路径。"""
    service = RetrieveService(dense=_Ok([_hit("x", 0.9)]), sparse=_Ok([]), embedder=_Embedder())
    opts = RetrieveOptions(use_rerank=False, relevance_threshold=0.0, diagnostics_enabled=False)
    result = await service.retrieve("q", opts)
    assert result.diagnostics is None
    assert [h.chunk_id for h in result.hits] == ["x"]
