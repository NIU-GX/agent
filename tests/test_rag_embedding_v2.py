"""向量化增强测试：token 切批、降批量重试、sparse 插拔、版本集合命名。"""

from __future__ import annotations

import pytest
from rag.embedding import MIN_BATCH_SIZE, Vectorizer, _token_batches, estimate_tokens
from rag.models import Chunk, EmbeddingOptions
from rag.sparse import HashBM25SparseEncoder, bm25_sparse
from rag.store.milvus_store import versioned_collection


def test_token_batches_respect_item_and_token_limits():
    texts = [f"文本{i}" for i in range(10)]
    batches = _token_batches(texts, max_tokens=10_000, max_items=3)
    assert all(len(batch) <= 3 for batch in batches)
    assert sum(len(batch) for batch in batches) == 10

    # token 上限生效：长文本单独成批（CJK 近似 1 字 1 token）
    long_texts = ["字" * 400] * 3
    batches_long = _token_batches(long_texts, max_tokens=300, max_items=100)
    assert all(len(batch) == 1 for batch in batches_long)


def test_estimate_tokens_falls_back_to_length_approximation(monkeypatch):
    # 无 litellm 环境下退化为 len//2 近似且不抛错
    value = estimate_tokens("abcd")
    assert value >= 1


@pytest.mark.asyncio
async def test_vectorizer_batches_by_max_items():
    calls: list[list[str]] = []

    class _Embedder:
        async def embed(self, texts, *, model=None):
            calls.append(list(texts))
            return [[1.0, 0.0] for _ in texts]

    chunks = [
        Chunk(chunk_id=f"c{i}", doc_id="d", text=f"text {i}", metadata={"kind": "child"})
        for i in range(7)
    ]
    await Vectorizer(
        _Embedder(), EmbeddingOptions(model="m", batch_size=3), expected_dim=2
    ).vectorize(chunks)
    assert len(calls) == 3
    assert [len(call) for call in calls] == [3, 3, 1]


@pytest.mark.asyncio
async def test_batch_failure_halves_then_exhausts_with_error():
    attempts: list[int] = []

    class _FlakyThenOk:
        def __init__(self) -> None:
            self.fail_next = 1  # 首次整批失败 → 减半后恢复

        async def embed(self, texts, *, model=None):
            attempts.append(len(texts))
            if self.fail_next > 0:
                self.fail_next -= 1
                raise RuntimeError("provider hiccup")
            return [[0.5, 0.5] for _ in texts]

    embedder = _FlakyThenOk()
    chunks = [
        Chunk(chunk_id=f"c{i}", doc_id="d", text=f"内容 {i} 不一样", metadata={"kind": "child"})
        for i in range(8)
    ]
    await Vectorizer(embedder, EmbeddingOptions(model="m", batch_size=8), expected_dim=2).vectorize(
        chunks
    )
    # 失败后批量下降：第二次尝试的窗口小于首次
    assert len(attempts) >= 2 and attempts[1] < attempts[0]

    class _AlwaysFail:
        async def embed(self, texts, *, model=None):
            raise RuntimeError("down")

    small = [
        Chunk(chunk_id="s1", doc_id="d", text="唯一内容甲", metadata={"kind": "child"}),
        Chunk(chunk_id="s2", doc_id="d", text="唯一内容乙", metadata={"kind": "child"}),
        Chunk(chunk_id="s3", doc_id="d", text="唯一内容丙", metadata={"kind": "child"}),
    ]
    with pytest.raises(ValueError, match="exhausted"):
        await Vectorizer(_AlwaysFail(), EmbeddingOptions(model="m"), expected_dim=2).vectorize(small)


def test_hash_bm25_encoder_equivalent_to_legacy_function():
    encoder = HashBM25SparseEncoder()
    text = "企业知识库检索 quality"
    assert encoder.encode(text) == bm25_sparse(text)


def test_versioned_collection_naming():
    assert versioned_collection("kb_chunks_v2", None) == "kb_chunks_v2"
    assert versioned_collection("kb_chunks_v2", "default") == "kb_chunks_v2"
    assert versioned_collection("kb_chunks_v2", "bge-m3-v1") == "kb_chunks_v2__bge-m3-v1"


def test_min_batch_constant_documented():
    assert MIN_BATCH_SIZE >= 1
