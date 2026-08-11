"""向量化服务：输入约束、批处理、去重和维度契约集中在此处。"""

from __future__ import annotations

from typing import Protocol

from rag.models import Chunk, EmbeddingOptions
from rag.sparse import bm25_sparse


class EmbeddingClient(Protocol):
    async def embed(
        self,
        texts: list[str],
        *,
        model: str | None = None,
    ) -> list[list[float]]: ...


class Vectorizer:
    def __init__(
        self,
        client: EmbeddingClient,
        options: EmbeddingOptions,
        *,
        expected_dim: int | None = None,
    ) -> None:
        self.client = client
        self.options = options
        self.expected_dim = expected_dim

    async def vectorize(self, chunks: list[Chunk]) -> list[Chunk]:
        children = [chunk for chunk in chunks if chunk.metadata.get("kind") == "child"]
        unique_texts: list[str] = []
        positions: dict[str, list[Chunk]] = {}
        for chunk in children:
            text = _normalize(chunk.text, self.options.max_input_chars)
            if not text:
                raise ValueError(f"empty child chunk: {chunk.chunk_id}")
            positions.setdefault(text, []).append(chunk)
            if len(positions[text]) == 1:
                unique_texts.append(text)

        cache: dict[str, list[float]] = {}
        for start in range(0, len(unique_texts), self.options.batch_size):
            batch = unique_texts[start : start + self.options.batch_size]
            vectors = await self.client.embed(batch, model=self.options.model)
            if len(vectors) != len(batch):
                raise ValueError(
                    f"embedding batch mismatch: expected={len(batch)} actual={len(vectors)}"
                )
            for text, vector in zip(batch, vectors):
                self._validate_vector(vector)
                cache[text] = vector

        for text, matching in positions.items():
            for chunk in matching:
                chunk.dense_vector = cache[text]
                chunk.sparse_vector = bm25_sparse(text)
                chunk.metadata["embedding_model"] = self.options.model or "default"
                chunk.metadata["embedding_dim"] = len(cache[text])
        return chunks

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
