from __future__ import annotations

import json

import pytest

from rag.chunking import add_bidirectional_overlap, chunk_document
from rag.embedding import Vectorizer
from rag.ingest import run_parse
from rag.models import (
    Chunk,
    ChunkOptions,
    ChunkStrategy,
    EmbeddingOptions,
    IngestOptions,
    ParseMode,
    ParseOptions,
    ParsedDocument,
    QueueMessage,
)
from rag.mq import PARSE_LARGE_QUEUE, PARSE_SMALL_QUEUE, queue_for_message
from rag.parsing import ParseResult, normalize_mineru_result
from shared.schemas import RagStage


class _MemoryStore:
    def __init__(self, values: dict[str, bytes]) -> None:
        self.values = values

    async def get_bytes(self, key: str) -> bytes:
        return self.values[key]

    async def put_bytes(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> None:
        self.values[key] = data


class _Status:
    async def set_document_status(self, *args, **kwargs) -> None:
        return None

    async def set_job_stage(self, *args, **kwargs) -> None:
        return None


class _Parser:
    async def parse(self, raw: bytes, filename: str, options: ParseOptions) -> ParseResult:
        return ParseResult(
            text="# Report\n\nChart findings",
            assets=[{"type": "image", "page_idx": 0, "path": "images/0.png"}],
            metadata={"parser": "fake-mineru"},
        )


@pytest.mark.asyncio
async def test_multimodal_parse_persists_assets_and_mode():
    store = _MemoryStore({"raw/report.pdf": b"fake"})
    message = QueueMessage(
        job_id="j1",
        doc_id="d1",
        stage=RagStage.PARSE,
        payload_ref="raw/report.pdf",
        options=IngestOptions(parse=ParseOptions(mode=ParseMode.MULTIMODAL)),
    )
    await run_parse(message, store=store, status=_Status(), parser=_Parser())
    parsed = json.loads(store.values[message.payload_ref])
    assert parsed["assets"][0]["type"] == "image"
    assert parsed["metadata"]["parse_mode"] == "multimodal"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "strategy",
    [ChunkStrategy.FIXED, ChunkStrategy.SEMANTIC, ChunkStrategy.MOLECULE, ChunkStrategy.MODEL],
)
async def test_all_chunk_strategies_create_parent_child_chunks_with_bidirectional_context(strategy):
    text = "# Title\n\n" + "第一段讲解检索质量。第二段继续说明向量化策略。\n\n" * 20
    parsed = ParsedDocument(doc_id="d1", filename="report.md", text=text)

    class _Model:
        async def split(self, value: str, max_chars: int) -> list[str]:
            return [value[index : index + max_chars] for index in range(0, len(value), max_chars)]

    chunks = await chunk_document(
        parsed,
        ChunkOptions(
            strategy=strategy,
            child_size=160,
            parent_size=480,
            overlap_before=20,
            overlap_after=20,
        ),
        model_segmenter=_Model(),
    )
    children = [chunk for chunk in chunks if chunk.metadata["kind"] == "child"]
    assert children and all(chunk.parent_id for chunk in children)
    assert all(chunk.metadata["chunk_strategy"] == strategy.value for chunk in children)
    assert all(chunk.text.strip() for chunk in children)


def test_bidirectional_overlap_keeps_previous_and_next_context():
    chunks = add_bidirectional_overlap(["abcdef", "ghijkl", "mnopqr"], before=2, after=2)
    assert chunks[1] == "ef\nghijkl\nmn"


@pytest.mark.asyncio
async def test_vectorizer_deduplicates_and_validates_vectors():
    class _Embedder:
        def __init__(self) -> None:
            self.calls: list[list[str]] = []

        async def embed(self, texts: list[str], *, model: str | None = None) -> list[list[float]]:
            self.calls.append(texts)
            return [[1.0, 0.0] for _ in texts]

    embedder = _Embedder()
    chunks = [
        Chunk(chunk_id="c1", doc_id="d1", text="same content", metadata={"kind": "child"}),
        Chunk(chunk_id="c2", doc_id="d1", text="same content", metadata={"kind": "child"}),
    ]
    await Vectorizer(embedder, EmbeddingOptions(model="embed-v1"), expected_dim=2).vectorize(chunks)
    assert embedder.calls == [["same content"]]
    assert all(chunk.dense_vector == [1.0, 0.0] for chunk in chunks)
    assert all(chunk.metadata["embedding_model"] == "embed-v1" for chunk in chunks)


def test_mineru_result_keeps_structured_assets():
    result = normalize_mineru_result(
        {
            "markdown": "# Extracted\n\n![chart](images/chart.png)",
            "content_list": [{"type": "image", "page_idx": 0}, {"type": "text", "page_idx": 0}],
        },
        mode=ParseMode.OCR,
    )
    assert result.metadata["parse_mode"] == "ocr"
    assert result.assets == [{"type": "image", "page_idx": 0}]


def test_parse_queue_routes_large_documents_without_payload_expiration():
    small = QueueMessage(job_id="s", doc_id="d", stage=RagStage.PARSE, payload_ref="raw/s", source_size_bytes=1)
    large = QueueMessage(
        job_id="l",
        doc_id="d",
        stage=RagStage.PARSE,
        payload_ref="raw/l",
        source_size_bytes=8 * 1024 * 1024,
    )
    assert queue_for_message(small) == PARSE_SMALL_QUEUE
    assert queue_for_message(large) == PARSE_LARGE_QUEUE
