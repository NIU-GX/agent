"""入库各阶段实现入口：parse / chunk / embed / index。

逻辑已迁移到 rag.pipeline.stages 的 Stage 类（V2 契约）；本模块保留旧
run_* 调用面与切分辅助函数，供既有测试与 V1 worker 路径使用。
"""

from __future__ import annotations

from typing import Any, Protocol

from shared.config import settings
from shared.logging import get_logger
from shared.schemas import RagStage

from rag.chunking import ModelSegmenter
from rag.chunking import chunk_document as _chunk_document
from rag.chunking import parent_child_chunk as _parent_child_chunk
from rag.embedding import EmbeddingClient
from rag.models import Chunk, ParsedDocument, QueueMessage
from rag.parsing import DocumentParser
from rag.pipeline.stages import (
    STAGE_REGISTRY,
    LexicalSink,
    ObjectStore,
    ParentSink,
    StageArtifact,
    StageContext,
    StatusUpdater,
    VectorStore,
)

logger = get_logger(__name__)


class Embedder(EmbeddingClient, Protocol):
    pass


async def _run_stage(
    stage: RagStage,
    msg: QueueMessage,
    *,
    store: ObjectStore,
    status: StatusUpdater,
    embedder: Embedder | None = None,
    model_segmenter: ModelSegmenter | None = None,
    vector_store: VectorStore | None = None,
    lexical_sink: LexicalSink | None = None,
    parent_sink: ParentSink | None = None,
    parser: DocumentParser | None = None,
) -> StageArtifact:
    """按注册表执行单个阶段，返回标准产物。"""
    ctx = StageContext(
        msg=msg,
        store=store,
        status=status,
        embedder=embedder,
        model_segmenter=model_segmenter,
        vector_store=vector_store,
        lexical_sink=lexical_sink,
        parent_sink=parent_sink,
        parser=parser,
    )
    return await STAGE_REGISTRY[stage].run(ctx)


# ---------------------------------------------------------------------------
# 兼容包装（旧调用面：签名与行为不变）
# ---------------------------------------------------------------------------


async def run_parse(
    msg: QueueMessage,
    *,
    store: ObjectStore,
    status: StatusUpdater,
    parser: DocumentParser | None = None,
) -> StageArtifact:
    """从 MinIO 拉取原文，按文档策略解析为 Markdown 与结构化元数据。"""
    return await _run_stage(RagStage.PARSE, msg, store=store, status=status, parser=parser)


async def run_chunk(
    msg: QueueMessage,
    *,
    store: ObjectStore,
    status: StatusUpdater,
    model_segmenter: ModelSegmenter | None = None,
) -> StageArtifact:
    """按文档策略切分；父块保存上下文，子块用于检索。"""
    # 旧调用面不持久化父块（保持原行为）；worker V2 路径经 ChunkStage 注入 parent_sink。
    return await _run_stage(RagStage.CHUNK, msg, store=store, status=status, model_segmenter=model_segmenter)


async def run_embed(
    msg: QueueMessage,
    *,
    store: ObjectStore,
    embedder: Embedder,
    status: StatusUpdater,
    batch_size: int | None = None,
) -> StageArtifact:
    """向量化子块，集中校验模型、输入长度、维度与重复文本。"""
    if batch_size is not None:
        msg.options.embedding = msg.options.embedding.model_copy(update={"batch_size": batch_size})
    return await _run_stage(RagStage.EMBED, msg, store=store, status=status, embedder=embedder)


async def run_index(
    msg: QueueMessage,
    *,
    store: ObjectStore,
    vector_store: VectorStore,
    status: StatusUpdater,
    lexical_sink: LexicalSink | None = None,
) -> StageArtifact:
    """幂等写入 Milvus 子块，可选同步词法索引。"""
    return await _run_stage(
        RagStage.INDEX,
        msg,
        store=store,
        status=status,
        vector_store=vector_store,
        lexical_sink=lexical_sink,
    )


# ---------------------------------------------------------------------------
# 切分辅助（保留旧导入面；实现见 rag.chunking）
# ---------------------------------------------------------------------------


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


def chunk_document(parsed: ParsedDocument, options: Any, *, model_segmenter: ModelSegmenter | None = None) -> list[Chunk]:
    """委托 rag.chunking 的同名函数（旧导入面）。"""
    return _chunk_document(parsed, options, model_segmenter=model_segmenter)


__all__ = [
    "chunk_document",
    "parent_child_chunk",
    "recursive_split",
    "run_chunk",
    "run_embed",
    "run_index",
    "run_parse",
]
