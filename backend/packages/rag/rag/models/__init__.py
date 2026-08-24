"""RAG 领域模型：文档块、检索结果、队列消息载荷。"""

from __future__ import annotations

from enum import Enum
from typing import Any

from pydantic import BaseModel, Field

from shared.schemas import RagStage


class ParseMode(str, Enum):
    """文档解析路径。"""

    TEXT = "text"
    MULTIMODAL = "multimodal"
    OCR = "ocr"
    MEDIA = "media"


class ChunkStrategy(str, Enum):
    """文本切分策略。"""

    FIXED = "fixed"
    SEMANTIC = "semantic"
    MODEL = "model"
    MOLECULE = "molecule"


class ParseOptions(BaseModel):
    mode: ParseMode = ParseMode.TEXT
    language: str = "ch"
    extract_images: bool = True


class ChunkOptions(BaseModel):
    strategy: ChunkStrategy = ChunkStrategy.MOLECULE
    child_size: int = Field(default=800, ge=128, le=20_000)
    parent_size: int = Field(default=2_400, ge=256, le=60_000)
    overlap_before: int = Field(default=120, ge=0, le=4_000)
    overlap_after: int = Field(default=120, ge=0, le=4_000)
    semantic_threshold: float = Field(default=0.18, ge=0.0, le=1.0)
    contextual_enrichment: bool = Field(
        default=False, description="为子块生成一行上下文摘要前置到向量化输入（默认关）"
    )


class EmbeddingOptions(BaseModel):
    model: str | None = None
    batch_size: int = Field(default=32, ge=1, le=512)
    max_input_chars: int = Field(default=12_000, ge=256, le=100_000)
    max_batch_tokens: int = Field(
        default=8_192, ge=256, le=1_000_000, description="按 token 总量切批的上限"
    )
    target_version: str | None = Field(
        default=None,
        description="reindex 迁移目标 embedding 版本；设置后向量写入版本隔离集合",
    )


class IngestOptions(BaseModel):
    """每个文档版本持久化的入库策略，可在重试/重放时复用。"""

    parse: ParseOptions = Field(default_factory=ParseOptions)
    chunk: ChunkOptions = Field(default_factory=ChunkOptions)
    embedding: EmbeddingOptions = Field(default_factory=EmbeddingOptions)


class Chunk(BaseModel):
    """切分后的文本块，入库与检索的基本单位。"""

    chunk_id: str
    doc_id: str
    parent_id: str | None = None
    text: str
    metadata: dict[str, Any] = Field(default_factory=dict)
    # dense / sparse 在 embed / index 阶段填充
    dense_vector: list[float] | None = None
    sparse_vector: dict[int, float] | None = None


class ParsedDocument(BaseModel):
    """Parse 阶段产出：Markdown 文本、页面结构与可追溯资源。"""

    doc_id: str
    filename: str
    text: str
    sections: list[dict[str, Any]] = Field(default_factory=list)
    assets: list[dict[str, Any]] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)


class RetrievalHit(BaseModel):
    """单条召回结果。"""

    chunk_id: str
    doc_id: str
    text: str
    source: str = ""
    score: float = 0.0
    metadata: dict[str, Any] = Field(default_factory=dict)
    parent_id: str | None = None
    tenant_id: str | None = None
    kb_id: str | None = None
    document_version_id: str | None = None


class LegStats(BaseModel):
    """单路召回统计。"""

    hits: int = 0
    degraded: bool = False
    error_code: str | None = None


class StageTiming(BaseModel):
    """检索单阶段耗时与候选数。"""

    stage: str
    ms: float = 0.0
    candidates_in: int = 0
    candidates_out: int = 0


class RetrievalDiagnostics(BaseModel):
    """一次在线检索的结构化诊断数据（SSE / Eval 复用）。"""

    stages: list[StageTiming] = Field(default_factory=list)
    legs: dict[str, LegStats] = Field(default_factory=dict)
    degraded_legs: list[str] = Field(default_factory=list)
    fusion_mode: str = "rrf"
    rerank_mode_effective: str | None = None
    mmr_enabled: bool = False
    threshold_dropped: int = 0


class RetrievalResult(BaseModel):
    """检索编排最终输出，直接喂给 Agent / Eval。"""

    query: str
    hits: list[RetrievalHit] = Field(default_factory=list)
    rewritten_queries: list[str] = Field(default_factory=list)
    context_text: str = ""
    diagnostics: RetrievalDiagnostics | None = None


class QueueMessage(BaseModel):
    """RabbitMQ 消息体：大对象只放 MinIO，这里只带引用。"""

    job_id: str
    doc_id: str
    stage: RagStage
    payload_ref: str = Field(description="MinIO object key 或阶段中间产物路径")
    attempt: int = 0
    content_hash: str | None = None
    document_version_id: str | None = None
    tenant_id: str | None = None
    kb_id: str | None = None
    outbox_event_id: str | None = None
    source_size_bytes: int = Field(default=0, ge=0)
    options: IngestOptions = Field(default_factory=IngestOptions)
