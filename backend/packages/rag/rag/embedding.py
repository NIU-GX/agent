"""向量化服务：输入约束、批处理、去重和维度契约集中在此处。

批处理按 token 总量切批（LiteLLM tokenizer 估算，退化 len/2 近似）；
批次失败自动减半重试至最小批，耗尽后整阶段失败（embed_batch_exhausted）。
"""

from __future__ import annotations

from typing import Protocol

from rag.chunking import embedding_input_text
from rag.models import Chunk, EmbeddingOptions
from rag.sparse import HashBM25SparseEncoder, SparseEncoder

#: 批次失败减半重试的最小批量；低于此仍失败则整阶段失败
MIN_BATCH_SIZE = 4


class EmbeddingClient(Protocol):
    async def embed(
        self,
        texts: list[str],
        *,
        model: str | None = None,
    ) -> list[list[float]]: ...


def estimate_tokens(text: str) -> int:
    """token 数估算：优先 LiteLLM tokenizer，失败退化为 len/2 近似。"""
    try:
        from litellm import token_counter  # type: ignore[import-not-found]

        return int(token_counter(text=text))
    except Exception:  # noqa: BLE001 — 任何 tokenizer 异常都走近似
        return max(1, len(text) // 2)


def _token_batches(texts: list[str], *, max_tokens: int, max_items: int) -> list[list[str]]:
    """按累计 token 与条数双上限切批；单条超限时独立成批（由长度校验兜底）。"""
    batches: list[list[str]] = []
    current: list[str] = []
    current_tokens = 0
    for text in texts:
        cost = estimate_tokens(text)
        if current and (current_tokens + cost > max_tokens or len(current) >= max_items):
            batches.append(current)
            current, current_tokens = [], 0
        current.append(text)
        current_tokens += cost
    if current:
        batches.append(current)
    return batches


class Vectorizer:
    def __init__(
        self,
        client: EmbeddingClient,
        options: EmbeddingOptions,
        *,
        expected_dim: int | None = None,
        sparse_encoder: SparseEncoder | None = None,
    ) -> None:
        self.client = client
        self.options = options
        self.expected_dim = expected_dim
        self.sparse_encoder = sparse_encoder or HashBM25SparseEncoder()

    async def vectorize(self, chunks: list[Chunk]) -> list[Chunk]:
        children = [chunk for chunk in chunks if chunk.metadata.get("kind") == "child"]
        unique_texts: list[str] = []
        positions: dict[str, list[Chunk]] = {}
        for chunk in children:
            # 有 context_hint 时以 hint+原文 作为向量化输入；命中返回仍为原 text
            text = _normalize(embedding_input_text(chunk), self.options.max_input_chars)
            if not text:
                raise ValueError(f"empty child chunk: {chunk.chunk_id}")
            positions.setdefault(text, []).append(chunk)
            if len(positions[text]) == 1:
                unique_texts.append(text)

        cache: dict[str, list[float]] = {}
        batches = _token_batches(
            unique_texts,
            max_tokens=self.options.max_batch_tokens,
            max_items=self.options.batch_size,
        )
        for batch in batches:
            vectors = await self._embed_with_halving_retry(batch)
            for text, vector in zip(batch, vectors):
                self._validate_vector(vector)
                cache[text] = vector

        for text, matching in positions.items():
            for chunk in matching:
                chunk.dense_vector = cache[text]
                chunk.sparse_vector = self.sparse_encoder.encode(text)
                chunk.metadata["embedding_model"] = self.options.model or "default"
                chunk.metadata["embedding_dim"] = len(cache[text])
        return chunks

    async def _embed_with_halving_retry(self, batch: list[str]) -> list[list[float]]:
        """批失败减半重试；低于最小批量仍失败则抛 embed_batch_exhausted。"""
        size = len(batch)
        offset = 0
        results: list[list[float]] = []
        while offset < len(batch):
            window = batch[offset : offset + size]
            try:
                vectors = await self.client.embed(window, model=self.options.model)
                if len(vectors) != len(window):
                    raise ValueError(
                        f"embedding batch mismatch: expected={len(window)} actual={len(vectors)}"
                    )
                results.extend(vectors)
                offset += len(window)
            except Exception:
                if size // 2 < MIN_BATCH_SIZE and size <= MIN_BATCH_SIZE:
                    raise ValueError(
                        "embed batch exhausted after halving retries"
                    ) from None
                size = max(size // 2, MIN_BATCH_SIZE)
        return results

    def _validate_vector(self, vector: list[float]) -> None:
        if not vector:
            raise ValueError("embedding provider returned an empty vector")
        if self.expected_dim and len(vector) != self.expected_dim:
            raise ValueError(
                f"embedding dimension mismatch: expected={self.expected_dim} actual={len(vector)}"
            )


def _normalize(text: str, max_chars: int) -> str:
    value = " ".join(text.split())
    if len(value) > max_chars:
        raise ValueError(f"chunk exceeds embedding input limit ({max_chars} chars)")
    return value
