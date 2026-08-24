"""RAG Worker：消费 RabbitMQ 四阶段队列，写入 MinIO / Milvus，状态回写 Postgres。

V2 编排（rag_pipeline_v2=true，默认）：依赖装配一次，消息到达后从
STAGE_REGISTRY 取阶段执行，产物（stats/lineage/耗时）随 complete_stage 落库。
关闭开关时仅跳过产物字段写入，便于回滚。
"""

from __future__ import annotations

import asyncio
import json
import os
import time

from llm_gateway import LLMGateway, build_rate_limiter
from rag.chunking import LLMModelSegmenter
from rag.models import QueueMessage
from rag.mq import OutboxDispatcher, RagConsumer, connect_rabbitmq
from rag.observe import classify_exception, flush as observe_flush, start_job_trace
from rag.pipeline.stages import STAGE_REGISTRY, StageContext
from rag.store import MilvusVectorStore, MinioObjectStore, OpenSearchLexicalStore
from shared.config import settings
from shared.db import Database, PostgresStatusStore, PostgresUsageRecorder
from shared.logging import get_logger
from shared.rag_store import ProductionRagStore
from shared.schemas import RAG_ERROR_HINTS, RagStage

logger = get_logger(__name__)


class _NoopStatus:
    async def set_document_status(self, *args, **kwargs) -> None:  # noqa: ANN002, ANN003
        return None

    async def set_job_stage(self, *args, **kwargs) -> None:  # noqa: ANN002, ANN003
        return None


async def main() -> None:
    stage_env = os.getenv("STAGE", "all").lower()
    db = Database()
    await db.ensure_schema()
    status = PostgresStatusStore(db)
    rag_store = ProductionRagStore(db)
    await rag_store.bootstrap_legacy()
    usage = PostgresUsageRecorder(db)
    rate_limiter = await build_rate_limiter()
    llm = LLMGateway(rate_limiter=rate_limiter, usage_recorder=usage)

    store = MinioObjectStore()
    vector_store = MilvusVectorStore()
    vector_store.connect()
    lexical_store = OpenSearchLexicalStore() if settings.opensearch_url else None
    if lexical_store:
        await lexical_store.ensure_index()
    logger.info("worker infra ready: minio + milvus + postgres")

    noop_status = _NoopStatus()

    # 阶段依赖一次性装配；parent / lexical 写入由对应 Stage 通过 sink 完成。
    base_ctx_kwargs = dict(
        store=store,
        status=noop_status,
        embedder=llm,
        model_segmenter=LLMModelSegmenter(llm),
        vector_store=vector_store,
        lexical_sink=lexical_store,
        parent_sink=rag_store,
        chat=llm,
    )

    async def _process(msg: QueueMessage, operation) -> bool:
        """Outbox owns transition; consumer acknowledgement never advances a skipped event."""
        is_large_parse = (
            msg.stage == RagStage.PARSE
            and msg.source_size_bytes >= settings.rag_large_file_threshold_bytes
        )
        lease_seconds = (
            settings.rag_large_stage_lease_seconds if is_large_parse else settings.rag_stage_lease_seconds
        )
        claimed = await rag_store.claim_stage(msg.job_id, lease_seconds=lease_seconds)
        if claimed is None:
            logger.info("ignore duplicate or leased stage run=%s", msg.job_id)
            return False
        msg.attempt = int(claimed["attempt"])
        trace = start_job_trace(
            msg.job_id,
            metadata={
                "stage": msg.stage.value,
                "doc_id": msg.doc_id,
                "kb_id": msg.kb_id or "",
                "attempt": msg.attempt,
            },
        )
        trace.start_stage(msg.stage.value)
        started = time.perf_counter()
        try:
            timeout = None
            if msg.stage == RagStage.PARSE:
                timeout = (
                    settings.rag_large_parser_timeout_seconds
                    if is_large_parse
                    else settings.rag_parser_timeout_seconds
                )
            if timeout:
                artifact = await asyncio.wait_for(operation(msg), timeout=timeout)
            else:
                artifact = await operation(msg)
            duration_ms = int((time.perf_counter() - started) * 1000)
            chunk_count = None
            if msg.stage == RagStage.INDEX:
                raw = json.loads((await store.get_bytes(msg.payload_ref)).decode("utf-8"))
                chunk_count = sum(1 for item in raw if (item.get("metadata") or {}).get("kind") == "child")
            extra: dict = {}
            if settings.rag_pipeline_v2:
                extra = dict(
                    stats=artifact.stats,
                    prev_payload_ref=artifact.lineage.get("prev_payload_ref"),
                    duration_ms=duration_ms,
                )
                # V2 直接信任产物统计，省去上面的二次解析
                if artifact.stats.get("chunk_count") is not None:
                    chunk_count = artifact.stats["chunk_count"]
            await rag_store.complete_stage(
                run_id=msg.job_id,
                payload_ref=msg.payload_ref,
                content_hash=msg.content_hash,
                chunk_count=chunk_count,
                **extra,
            )
            trace.end_stage(stats={**getattr(artifact, "stats", {}), "duration_ms": duration_ms})
            trace.finish(status="succeeded")
        except Exception as exc:  # noqa: BLE001
            logger.exception("stage failed run=%s", msg.job_id)
            code = classify_exception(exc)
            hint = RAG_ERROR_HINTS.get(code)
            await rag_store.fail_stage(
                run_id=msg.job_id, error=str(exc), retryable=True, error_code=code.value
            )
            trace.end_stage(stats={"duration_ms": int((time.perf_counter() - started) * 1000)}, error_code=code.value)
            trace.finish(status="failed")
            if hint:
                logger.info("failure hint run=%s code=%s hint=%s", msg.job_id, code.value, hint)
        finally:
            observe_flush()
        return False

    async def run_stage(msg: QueueMessage):
        """从注册表执行消息对应阶段，返回标准产物。"""
        ctx = StageContext(msg=msg, **base_ctx_kwargs)
        # reindex 目标版本 → 写入版本隔离 collection（default 走主集合）
        target_version = msg.options.embedding.target_version
        if msg.stage == RagStage.INDEX and target_version and target_version != "default":
            ctx.vector_store = _resolve_versioned_store(target_version)
        return await STAGE_REGISTRY[msg.stage].run(ctx)

    _versioned_stores: dict[str, MilvusVectorStore] = {}

    def _resolve_versioned_store(version: str) -> MilvusVectorStore:
        cached = _versioned_stores.get(version)
        if cached is None:
            from rag.store.milvus_store import versioned_collection

            cached = MilvusVectorStore(
                collection=versioned_collection(vector_store.collection_name, version)
            )
            _versioned_stores[version] = cached
        return cached

    handlers = {stage: (lambda m: _process(m, run_stage)) for stage in RagStage}

    stages = list(RagStage) if stage_env == "all" else [RagStage(value.strip()) for value in stage_env.split(",")]
    conn = await connect_rabbitmq()
    logger.info(
        "worker connected, stages=%s pipeline_v2=%s", [s.value for s in stages], settings.rag_pipeline_v2
    )

    tasks = [asyncio.create_task(OutboxDispatcher(store=rag_store).run(conn))]
    for stage in stages:
        if stage == RagStage.PARSE:
            tasks.extend(
                [
                    asyncio.create_task(
                        RagConsumer(stage=stage, handler=handlers[stage], parse_lane="small").run(conn)
                    ),
                    asyncio.create_task(
                        RagConsumer(stage=stage, handler=handlers[stage], parse_lane="large").run(conn)
                    ),
                ]
            )
        else:
            tasks.append(asyncio.create_task(RagConsumer(stage=stage, handler=handlers[stage]).run(conn)))
    try:
        await asyncio.gather(*tasks)
    finally:
        await llm.aclose()
        await db.aclose()
        await conn.close()


if __name__ == "__main__":
    asyncio.run(main())
