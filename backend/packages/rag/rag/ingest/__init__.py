"""入库各阶段实现：parse / chunk / embed / index。

每个 stage 函数签名统一为 async (msg, deps) -> None，便于 Worker 注册与单测。
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Protocol

from shared.logging import get_logger
from shared.config import settings

from rag.chunking import ModelSegmenter, chunk_document, parent_child_chunk as _parent_child_chunk
from rag.embedding import EmbeddingClient, Vectorizer
from rag.models import Chunk, ParsedDocument, QueueMessage
from rag.parsing import DocumentParser, parser_for

logger = get_logger(__name__)


class ObjectStore(Protocol):
    """MinIO 抽象，便于单测 mock。"""

    async def get_bytes(self, key: str) -> bytes: ...

    async def put_bytes(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> None: ...


class VectorStore(Protocol):
    """Milvus 抽象。"""

    async def upsert_chunks(self, chunks: list[Chunk]) -> None: ...

    async def delete_by_doc_id(self, doc_id: str) -> None: ...


class Embedder(EmbeddingClient, Protocol):
    pass


class StatusUpdater(Protocol):
    """更新 Postgres 中文档/Job 状态。"""

    async def set_document_status(self, doc_id: str, status: str, *, error: str | None = None, chunk_count: int | None = None) -> None: ...

    async def set_job_stage(self, job_id: str, stage: str, status: str, *, error: str | None = None, attempt: int = 0) -> None: ...


# ---------------------------------------------------------------------------
# Parse
# ---------------------------------------------------------------------------

async def run_parse(
    msg: QueueMessage,
    *,
    store: ObjectStore,
    status: StatusUpdater,
    parser: DocumentParser | None = None,
) -> None:
    """从 MinIO 拉取原文，按文档策略解析为 Markdown 与结构化元数据。"""
    await status.set_job_stage(msg.job_id, "parse", "running", attempt=msg.attempt)
    await status.set_document_status(msg.doc_id, "parsing")

    raw = await store.get_bytes(msg.payload_ref)
    filename = Path(msg.payload_ref).name
    result = await (parser or parser_for(msg.options.parse)).parse(raw, filename, msg.options.parse)

    parsed = ParsedDocument(
        doc_id=msg.doc_id,
        filename=filename,
        text=result.text,
        sections=result.sections,
        assets=result.assets,
        metadata={
            "source_key": msg.payload_ref,
            "tenant_id": msg.tenant_id or "",
            "kb_id": msg.kb_id or "",
            "document_version_id": msg.document_version_id or "",
            "parse_mode": msg.options.parse.mode.value,
            **result.metadata,
        },
    )
    out_key = f"parsed/{msg.document_version_id or msg.doc_id}.json"
    await store.put_bytes(out_key, parsed.model_dump_json().encode("utf-8"), "application/json")
    # 后续阶段通过 payload_ref 读取 parsed json
    msg.payload_ref = out_key
    msg.content_hash = hashlib.sha256(result.text.encode("utf-8")).hexdigest()

    await status.set_job_stage(msg.job_id, "parse", "succeeded", attempt=msg.attempt)
    logger.info(
        "parse done doc_id=%s chars=%s mode=%s assets=%s",
        msg.doc_id,
        len(result.text),
        msg.options.parse.mode.value,
        len(result.assets),
    )


# ---------------------------------------------------------------------------
# Chunk
# ---------------------------------------------------------------------------

async def run_chunk(
    msg: QueueMessage,
    *,
    store: ObjectStore,
    status: StatusUpdater,
    model_segmenter: ModelSegmenter | None = None,
) -> None:
    """按文档策略切分；父块保存上下文，子块用于检索。"""
    await status.set_job_stage(msg.job_id, "chunk", "running", attempt=msg.attempt)
    await status.set_document_status(msg.doc_id, "chunking")

    parsed = ParsedDocument.model_validate_json(await store.get_bytes(msg.payload_ref))
    chunks = await chunk_document(parsed, msg.options.chunk, model_segmenter=model_segmenter)
    out_key = f"chunks/{msg.document_version_id or msg.doc_id}.json"
    payload = json.dumps([c.model_dump() for c in chunks], ensure_ascii=False).encode("utf-8")
    await store.put_bytes(out_key, payload, "application/json")
    msg.payload_ref = out_key

    await status.set_document_status(msg.doc_id, "chunking", chunk_count=len(chunks))
    await status.set_job_stage(msg.job_id, "chunk", "succeeded", attempt=msg.attempt)
    logger.info(
        "chunk done doc_id=%s count=%s strategy=%s",
        msg.doc_id,
        len(chunks),
        msg.options.chunk.strategy.value,
    )


def recursive_split(text: str, size: int, overlap: int) -> list[str]:
    """按段落优先的递归切分（简化版 LangChain RecursiveCharacterTextSplitter）。"""
    if len(text) <= size:
        return [text] if text.strip() else []

    separators = ["\n\n", "\n", "。", ".", " ", ""]
    for sep in separators:
        if sep == "":
            parts = [text[i : i + size] for i in range(0, len(text), max(size - overlap, 1))]
            return [p for p in parts if p.strip()]
        if sep in text:
            pieces = text.split(sep)
            break
    else:
        pieces = [text]

    chunks: list[str] = []
    buf = ""
    for piece in pieces:
        candidate = f"{buf}{sep}{piece}" if buf else piece
        if len(candidate) <= size:
            buf = candidate
        else:
            if buf.strip():
                chunks.append(buf.strip())
            if len(piece) > size:
                chunks.extend(recursive_split(piece, size, overlap))
                buf = ""
            else:
                buf = piece
    if buf.strip():
        chunks.append(buf.strip())
    if overlap <= 0 or len(chunks) < 2:
        return chunks
    # 分隔符切分也要保留重叠，避免句子/段落边界信息丢失。
    return [chunks[0]] + [chunks[i - 1][-overlap:] + "\n" + chunk for i, chunk in enumerate(chunks[1:], 1)]


def parent_child_chunk(
    parsed: ParsedDocument,
    *,
    child_size: int,
    child_overlap: int,
    parent_size: int,
) -> list[Chunk]:
    """兼容原有调用面，实际实现已迁移到 rag.chunking。"""
    return _parent_child_chunk(
        parsed,
        child_size=child_size,
        child_overlap=child_overlap,
        parent_size=parent_size,
    )


# ---------------------------------------------------------------------------
# Embed
# ---------------------------------------------------------------------------

async def run_embed(
    msg: QueueMessage,
    *,
    store: ObjectStore,
    embedder: Embedder,
    status: StatusUpdater,
    batch_size: int | None = None,
) -> None:
    """向量化子块，集中校验模型、输入长度、维度与重复文本。"""
    await status.set_job_stage(msg.job_id, "embed", "running", attempt=msg.attempt)
    await status.set_document_status(msg.doc_id, "embedding")

    raw = json.loads((await store.get_bytes(msg.payload_ref)).decode("utf-8"))
    chunks = [Chunk.model_validate(item) for item in raw]
    options = msg.options.embedding
    if batch_size is not None:
        options = options.model_copy(update={"batch_size": batch_size})
    await Vectorizer(embedder, options, expected_dim=settings.milvus_dim).vectorize(chunks)

    out_key = f"embedded/{msg.document_version_id or msg.doc_id}.json"
    payload = json.dumps([c.model_dump() for c in chunks], ensure_ascii=False).encode("utf-8")
    await store.put_bytes(out_key, payload, "application/json")
    msg.payload_ref = out_key

    await status.set_job_stage(msg.job_id, "embed", "succeeded", attempt=msg.attempt)
    logger.info("embed done doc_id=%s count=%s model=%s", msg.doc_id, len(chunks), options.model)


# ---------------------------------------------------------------------------
# Index
# ---------------------------------------------------------------------------

async def run_index(
    msg: QueueMessage,
    *,
    store: ObjectStore,
    vector_store: VectorStore,
    status: StatusUpdater,
) -> None:
    """幂等写入 Milvus：先按 doc_id 删除旧版本，再 upsert。"""
    await status.set_job_stage(msg.job_id, "index", "running", attempt=msg.attempt)
    await status.set_document_status(msg.doc_id, "indexing")

    raw = json.loads((await store.get_bytes(msg.payload_ref)).decode("utf-8"))
    chunks = [Chunk.model_validate(item) for item in raw]

    # 不删除旧版本：新 version 完整写入后由元数据层原子切换 active version。
    children = [c for c in chunks if c.metadata.get("kind") == "child"]
    await vector_store.upsert_chunks(children)

    await status.set_document_status(msg.doc_id, "ready", chunk_count=len(children))
    await status.set_job_stage(msg.job_id, "index", "succeeded", attempt=msg.attempt)
    logger.info("index done doc_id=%s count=%s", msg.doc_id, len(children))
