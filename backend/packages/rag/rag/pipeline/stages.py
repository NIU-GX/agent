"""入库阶段契约：StageContext / IngestStage / StageArtifact / STAGE_REGISTRY。

每个阶段实现为无状态类，依赖统一从 StageContext 读取；阶段产物（StageArtifact）
携带统计与血缘，由 worker 编排层落库。本模块只做逻辑搬迁与契约定义，
行为与旧 run_* 实现保持等价。
"""

from __future__ import annotations

import base64
import hashlib
import json
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any, Protocol

import httpx
from pydantic import BaseModel, Field
from shared.config import settings
from shared.errors import StageError
from shared.logging import get_logger
from shared.schemas import RagErrorCode, RagStage

from rag.chunking import ModelSegmenter, chunk_document
from rag.embedding import EmbeddingClient, Vectorizer
from rag.models import Chunk, ParsedDocument, QueueMessage
from rag.parsing import DocumentParser, evaluate_parse_quality, parser_for

logger = get_logger(__name__)


class ObjectStore(Protocol):
    """MinIO 抽象，便于单测 mock。"""

    async def get_bytes(self, key: str) -> bytes: ...

    async def put_bytes(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> None: ...


class VectorStore(Protocol):
    """Milvus 抽象。"""

    async def upsert_chunks(self, chunks: list[Chunk]) -> None: ...

    async def delete_by_doc_id(self, doc_id: str) -> None: ...


class StatusUpdater(Protocol):
    """更新 Postgres 中文档/Job 状态。"""

    async def set_document_status(self, doc_id: str, status: str, *, error: str | None = None, chunk_count: int | None = None) -> None: ...

    async def set_job_stage(self, job_id: str, stage: str, status: str, *, error: str | None = None, attempt: int = 0) -> None: ...


class ParentSink(Protocol):
    """chunk 阶段持久化父块（供命中后上下文回填）。"""

    async def save_parent_chunks(self, document_version_id: str, chunks: list[dict[str, Any]]) -> None: ...


class LexicalSink(Protocol):
    """index 阶段子块写入词法索引（OpenSearch）。"""

    async def upsert_chunks(self, chunks: list[Chunk]) -> None: ...


class ChatClient(Protocol):
    """OpenAI 兼容 chat 接口（llm-gateway / 单测 mock）。"""

    async def chat(self, messages: list[dict[str, Any]], **kwargs: Any) -> dict[str, Any]: ...


class StageArtifact(BaseModel):
    """标准化阶段产物：payload 指针 + 统计 + 血缘。"""

    stage: RagStage
    status: str = "succeeded"
    payload_ref: str
    content_hash: str | None = None
    stats: dict[str, Any] = Field(default_factory=dict)
    lineage: dict[str, Any] = Field(default_factory=dict, description="含 prev_payload_ref")
    error_code: str | None = None
    hint: str | None = None


@dataclass(slots=True)
class StageContext:
    """单条消息执行时的不可变依赖装配。"""

    msg: QueueMessage
    store: ObjectStore
    status: StatusUpdater
    embedder: EmbeddingClient | None = None
    model_segmenter: ModelSegmenter | None = None
    vector_store: VectorStore | None = None
    lexical_sink: LexicalSink | None = None
    parent_sink: ParentSink | None = None
    parser: DocumentParser | None = None
    chat: ChatClient | None = None

    @property
    def version_key(self) -> str:
        return self.msg.document_version_id or self.msg.doc_id


class IngestStage(Protocol):
    """入库阶段协议：name 标识顺序，run 产出标准产物。"""

    stage: RagStage

    async def run(self, ctx: StageContext) -> StageArtifact: ...


# ---------------------------------------------------------------------------
# Parse
# ---------------------------------------------------------------------------


class ParseStage:
    stage = RagStage.PARSE

    async def run(self, ctx: StageContext) -> StageArtifact:
        msg = ctx.msg
        await ctx.status.set_job_stage(msg.job_id, "parse", "running", attempt=msg.attempt)
        await ctx.status.set_document_status(msg.doc_id, "parsing")

        prev_payload_ref = msg.payload_ref
        raw = await ctx.store.get_bytes(msg.payload_ref)
        filename = msg.payload_ref.rsplit("/", 1)[-1]
        parser = ctx.parser or parser_for(msg.options.parse)
        result = await parser.parse(raw, filename, msg.options.parse)

        # 质量门禁：空文本 / 乱码率 / 最小长度；strict 时阻断流水线
        quality, quality_code, quality_stats = evaluate_parse_quality(result.text)
        if quality == "degraded" and settings.rag_parse_quality_strict:
            raise StageError(
                quality_code or RagErrorCode.PARSE_QUALITY_DEGRADED,
                f"parse quality gate blocked document: {quality_code}",
                hint="文件可能为扫描件或编码异常；尝试 ocr 模式或更换源文件",
            )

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
                "parse_quality": quality,
            },
        )

        stored_assets = await self._store_assets(ctx, parsed)
        await self._caption_images(ctx, parsed)

        out_key = f"parsed/{ctx.version_key}.json"
        await ctx.store.put_bytes(out_key, parsed.model_dump_json().encode("utf-8"), "application/json")

        content_hash = hashlib.sha256(result.text.encode("utf-8")).hexdigest()
        artifact = StageArtifact(
            stage=self.stage,
            payload_ref=out_key,
            content_hash=content_hash,
            stats={
                "chars": len(result.text),
                "sections": len(result.sections),
                "assets": len(result.assets),
                "stored_assets": stored_assets,
                "mode": msg.options.parse.mode.value,
                "parser": str(parsed.metadata.get("parser", "")),
                "structure": str(parsed.metadata.get("structure", "fallback")),
                "parse_quality": quality,
                **quality_stats,
            },
            lineage={"prev_payload_ref": prev_payload_ref},
        )
        if quality == "degraded":
            artifact.error_code = (quality_code or RagErrorCode.PARSE_QUALITY_DEGRADED).value
        # 兼容旧编排路径：调用方仍从 msg 上读取推进后的引用
        msg.payload_ref = out_key
        msg.content_hash = content_hash

        await ctx.status.set_job_stage(msg.job_id, "parse", "succeeded", attempt=msg.attempt)
        logger.info(
            "parse done doc_id=%s chars=%s mode=%s assets=%s quality=%s",
            msg.doc_id,
            len(result.text),
            msg.options.parse.mode.value,
            len(result.assets),
            quality,
        )
        return artifact

    async def _store_assets(self, ctx: StageContext, parsed: ParsedDocument) -> int:
        """图片资产回存 MinIO（需配置 RAG_MINERU_ASSET_BASE_URL），返回成功数。"""
        base_url = settings.rag_mineru_asset_base_url.rstrip("/")
        if not base_url:
            return 0
        stored = 0
        for asset in parsed.assets:
            if asset.get("type") not in {"image", "chart"} or asset.get("object_key"):
                continue
            relative = asset.get("path") or asset.get("image_path") or asset.get("img_path")
            if not relative:
                continue
            try:
                async with httpx.AsyncClient(timeout=30) as client:
                    response = await client.get(f"{base_url}/{str(relative).lstrip('/')}")
                    response.raise_for_status()
                    data = response.content
                suffix = PurePosixPath(str(relative)).suffix.lower().lstrip(".") or "png"
                key = f"assets/{ctx.version_key}/{len(parsed.assets)}-{stored}.{suffix}"
                await ctx.store.put_bytes(key, data, f"image/{suffix}")
                asset["object_key"] = key
                stored += 1
            except Exception as exc:  # noqa: BLE001 — 资产回存尽力而为，不阻断入库
                logger.warning("asset store failed rel=%s: %s", relative, exc)
        return stored

    async def _caption_images(self, ctx: StageContext, parsed: ParsedDocument) -> None:
        """可选 VLM caption：为已回存的图片资产生成一行中文描述。"""
        if not settings.rag_vlm_caption_enabled or ctx.chat is None:
            return
        for asset in parsed.assets:
            if asset.get("type") not in {"image", "chart"} or asset.get("caption"):
                continue
            object_key = asset.get("object_key")
            if not object_key:
                continue
            try:
                data = await ctx.store.get_bytes(object_key)
                encoded = base64.b64encode(data).decode("ascii")
                body = await ctx.chat.chat(
                    [
                        {
                            "role": "user",
                            "content": [
                                {"type": "text", "text": "用一句中文概括图片内容，作为检索 caption。"},
                                {
                                    "type": "image_url",
                                    "image_url": {"url": f"data:image/png;base64,{encoded}"},
                                },
                            ],
                        }
                    ]
                )
                caption = str((((body.get("choices") or [{}])[0].get("message") or {}).get("content")) or "").strip()
                if caption:
                    asset["caption"] = caption[:500]
            except Exception as exc:  # noqa: BLE001 — caption 失败不影响入库
                logger.warning("vlm caption failed key=%s: %s", object_key, exc)


# ---------------------------------------------------------------------------
# Chunk
# ---------------------------------------------------------------------------


class ChunkStage:
    stage = RagStage.CHUNK

    async def run(self, ctx: StageContext) -> StageArtifact:
        msg = ctx.msg
        await ctx.status.set_job_stage(msg.job_id, "chunk", "running", attempt=msg.attempt)
        await ctx.status.set_document_status(msg.doc_id, "chunking")

        prev_payload_ref = msg.payload_ref
        parsed = ParsedDocument.model_validate_json(await ctx.store.get_bytes(msg.payload_ref))
        chunk_stats: dict[str, int] = {}
        chunks = await chunk_document(
            parsed,
            msg.options.chunk,
            model_segmenter=ctx.model_segmenter,
            stats_out=chunk_stats,
        )

        enriched_count = 0
        if msg.options.chunk.contextual_enrichment and ctx.chat is not None:
            from rag.chunking import apply_contextual_enrichment

            enriched_count = await apply_contextual_enrichment(
                chunks,
                chat=ctx.chat,
                store=ctx.store,
                cache_key=f"enrich/{ctx.version_key}.json",
            )

        out_key = f"chunks/{ctx.version_key}.json"
        payload = json.dumps([c.model_dump() for c in chunks], ensure_ascii=False).encode("utf-8")
        await ctx.store.put_bytes(out_key, payload, "application/json")

        child_count = sum(1 for c in chunks if c.metadata.get("kind") == "child")
        artifact = StageArtifact(
            stage=self.stage,
            payload_ref=out_key,
            content_hash=msg.content_hash,
            stats={
                "blocks": len(chunks),
                "child_count": child_count,
                "strategy": msg.options.chunk.strategy.value,
                "contextual_enriched": enriched_count,
                **chunk_stats,
            },
            lineage={"prev_payload_ref": prev_payload_ref},
        )
        msg.payload_ref = out_key

        if ctx.parent_sink is not None:
            await ctx.parent_sink.save_parent_chunks(msg.document_version_id or msg.doc_id, [
                c.model_dump() for c in chunks
            ])

        await ctx.status.set_document_status(msg.doc_id, "chunking", chunk_count=len(chunks))
        await ctx.status.set_job_stage(msg.job_id, "chunk", "succeeded", attempt=msg.attempt)
        logger.info(
            "chunk done doc_id=%s count=%s strategy=%s blocks=%s",
            msg.doc_id,
            len(chunks),
            msg.options.chunk.strategy.value,
            chunk_stats.get("structure_blocks", 0),
        )
        return artifact


# ---------------------------------------------------------------------------
# Embed
# ---------------------------------------------------------------------------


class EmbedStage:
    stage = RagStage.EMBED

    async def run(self, ctx: StageContext) -> StageArtifact:
        msg = ctx.msg
        assert ctx.embedder is not None, "embed stage requires an embedder"
        await ctx.status.set_job_stage(msg.job_id, "embed", "running", attempt=msg.attempt)
        await ctx.status.set_document_status(msg.doc_id, "embedding")

        prev_payload_ref = msg.payload_ref
        raw = json.loads((await ctx.store.get_bytes(msg.payload_ref)).decode("utf-8"))
        chunks = [Chunk.model_validate(item) for item in raw]
        options = msg.options.embedding
        await Vectorizer(ctx.embedder, options, expected_dim=settings.milvus_dim).vectorize(chunks)

        out_key = f"embedded/{ctx.version_key}.json"
        payload = json.dumps([c.model_dump() for c in chunks], ensure_ascii=False).encode("utf-8")
        await ctx.store.put_bytes(out_key, payload, "application/json")

        embedded_count = sum(1 for c in chunks if c.dense_vector is not None)
        artifact = StageArtifact(
            stage=self.stage,
            payload_ref=out_key,
            content_hash=msg.content_hash,
            stats={
                "vectors": embedded_count,
                "model": options.model or "default",
                "batch_size": options.batch_size,
            },
            lineage={"prev_payload_ref": prev_payload_ref},
        )
        msg.payload_ref = out_key

        await ctx.status.set_job_stage(msg.job_id, "embed", "succeeded", attempt=msg.attempt)
        logger.info("embed done doc_id=%s count=%s model=%s", msg.doc_id, len(chunks), options.model)
        return artifact


# ---------------------------------------------------------------------------
# Index
# ---------------------------------------------------------------------------


class IndexStage:
    stage = RagStage.INDEX

    async def run(self, ctx: StageContext) -> StageArtifact:
        msg = ctx.msg
        assert ctx.vector_store is not None, "index stage requires a vector store"
        await ctx.status.set_job_stage(msg.job_id, "index", "running", attempt=msg.attempt)
        await ctx.status.set_document_status(msg.doc_id, "indexing")

        prev_payload_ref = msg.payload_ref
        raw = json.loads((await ctx.store.get_bytes(msg.payload_ref)).decode("utf-8"))
        chunks = [Chunk.model_validate(item) for item in raw]

        # 不删除旧版本：新 version 完整写入后由元数据层原子切换 active version。
        children = [c for c in chunks if c.metadata.get("kind") == "child"]
        await ctx.vector_store.upsert_chunks(children)

        lexical_count = 0
        if ctx.lexical_sink is not None:
            await ctx.lexical_sink.upsert_chunks(children)
            lexical_count = len(children)

        artifact = StageArtifact(
            stage=self.stage,
            payload_ref=msg.payload_ref,
            content_hash=msg.content_hash,
            stats={"chunk_count": len(children), "lexical_upserted": lexical_count},
            lineage={"prev_payload_ref": prev_payload_ref},
        )

        await ctx.status.set_document_status(msg.doc_id, "ready", chunk_count=len(children))
        await ctx.status.set_job_stage(msg.job_id, "index", "succeeded", attempt=msg.attempt)
        logger.info("index done doc_id=%s count=%s", msg.doc_id, len(children))
        return artifact


#: 阶段注册表：键为阶段名，顺序即流水线契约顺序。
STAGE_REGISTRY: dict[RagStage, IngestStage] = {
    stage_cls.stage: stage_cls()  # type: ignore[abstract]
    for stage_cls in (ParseStage, ChunkStage, EmbedStage, IndexStage)
}
