"""入库流水线编排辅助：阶段顺序、状态映射、幂等键、V2 阶段契约。"""

from __future__ import annotations

from shared.schemas import DocumentStatus, RagStage

from rag.pipeline.stages import (
    STAGE_REGISTRY,
    ChunkStage,
    EmbedStage,
    IndexStage,
    IngestStage,
    ParseStage,
    StageArtifact,
    StageContext,
)

STAGE_ORDER: list[RagStage] = [
    RagStage.PARSE,
    RagStage.CHUNK,
    RagStage.EMBED,
    RagStage.INDEX,
]

STAGE_TO_DOC_STATUS: dict[RagStage, DocumentStatus] = {
    RagStage.PARSE: DocumentStatus.PARSING,
    RagStage.CHUNK: DocumentStatus.CHUNKING,
    RagStage.EMBED: DocumentStatus.EMBEDDING,
    RagStage.INDEX: DocumentStatus.INDEXING,
}


def next_stage(stage: RagStage) -> RagStage | None:
    try:
        idx = STAGE_ORDER.index(stage)
    except ValueError:
        return None
    if idx + 1 >= len(STAGE_ORDER):
        return None
    return STAGE_ORDER[idx + 1]


def idempotency_key(doc_id: str, stage: str, content_hash: str) -> str:
    return f"{doc_id}:{stage}:{content_hash}"


__all__ = [
    "STAGE_ORDER",
    "STAGE_REGISTRY",
    "STAGE_TO_DOC_STATUS",
    "ChunkStage",
    "EmbedStage",
    "IndexStage",
    "IngestStage",
    "ParseStage",
    "StageArtifact",
    "StageContext",
    "idempotency_key",
    "next_stage",
]
