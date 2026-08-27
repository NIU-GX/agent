"""依赖注入：Postgres / Redis / MinIO / Milvus / RabbitMQ / Agent 统一装配。"""

from __future__ import annotations

from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any

import aio_pika
from agent_core import AgentRuntime
from agent_core.platform import CapabilityBroker, PlatformMetrics, RabbitMQTriggerDispatcher
from agent_core.prompts import BUILTIN_PROMPT_SEEDS, BuiltinPromptProvider
from agent_core.skills import SkillRegistry, filesystem_skill_seeds
from agent_core.tools import ToolRegistry
from llm_gateway import LLMGateway, build_rate_limiter
from rag.models import RetrievalResult
from rag.mq import RagPublisher, declare_topology
from rag.retrieve import RetrievalScope, RetrieveService
from rag.retrieve.reranker import HttpReranker
from rag.store import (
    InMemoryVectorStore,
    MilvusVectorStore,
    MinioObjectStore,
    OpenSearchLexicalStore,
)
from shared.chat_store import ChatSessionStore
from shared.config import settings
from shared.dataset_store import EvalDatasetStore
from shared.db import Database, PostgresStatusStore, PostgresUsageRecorder
from shared.eval_case_store import EvalCaseStore
from shared.eval_run_store import EvalRunStore
from shared.logging import get_logger
from shared.mcp_store import McpStore
from shared.online_eval import OnlineJudgeService
from shared.platform_store import PlatformStore
from shared.prompt_store import PromptStore
from shared.rag_store import ProductionRagStore
from shared.run_store import AgentRunStore
from shared.skill_store import SkillStore
from shared.tool_store import ToolStore
from shared.voice_store import VoiceTranscriptStore
from voice import build_voice_service

from app.core.capability_bridge import CapabilitySync
from app.core.prompt_bridge import PromptStoreProvider

logger = get_logger(__name__)

#: 本次请求上下文内最近一次检索的诊断数据（SSE rag.diagnostics 事件用）
_rag_diagnostics_cv: ContextVar[dict[str, Any] | None] = ContextVar(
    "rag_diagnostics", default=None
)


def record_rag_diagnostics(data: dict[str, Any]) -> None:
    _rag_diagnostics_cv.set(data)


def take_rag_diagnostics() -> dict[str, Any] | None:
    """取走并清空当前上下文的诊断数据（幂等消费）。"""
    value = _rag_diagnostics_cv.get()
    _rag_diagnostics_cv.set(None)
    return value


# 请求级诊断存取：LangGraph 在子任务里执行工具节点，ContextVar 写入无法跨回
# SSE 生成器所在的外层任务；chat.py 往 retrieval_scope 塞一次性 _diag_key，
# 适配器按 key 存取，绕开任务边界（保留 ContextVar 路径兼容单测/直调）。
_DIAG_DEPOSIT: dict[str, dict[str, Any]] = {}
_DIAG_DEPOSIT_MAX = 1024


def deposit_rag_diagnostics(key: str, data: dict[str, Any]) -> None:
    if len(_DIAG_DEPOSIT) >= _DIAG_DEPOSIT_MAX:
        _DIAG_DEPOSIT.clear()
    _DIAG_DEPOSIT[key] = data


def take_deposited_rag_diagnostics(key: str) -> dict[str, Any] | None:
    return _DIAG_DEPOSIT.pop(key, None)


@dataclass
class AppState:
    llm: LLMGateway
    vector_store: Any
    object_store: Any
    retrieve: RetrieveService
    tools: ToolRegistry
    skills: SkillRegistry
    agent: AgentRuntime
    status: PostgresStatusStore
    db: Database
    prompts: PromptStore
    tool_store: ToolStore
    skill_store: SkillStore
    mcp_store: McpStore
    run_store: AgentRunStore
    chat_sessions: ChatSessionStore
    capability_sync: CapabilitySync
    rag_store: ProductionRagStore
    platform_store: PlatformStore | None = None
    platform_metrics: PlatformMetrics | None = None
    capability_broker: CapabilityBroker | None = None
    eval_cases: EvalCaseStore | None = None
    eval_runs: EvalRunStore | None = None
    eval_datasets: EvalDatasetStore | None = None
    online_eval: OnlineJudgeService | None = None
    online_eval_task: Any = None  # 后台循环 asyncio.Task（eval_online_enabled 门控）
    rabbit_conn: aio_pika.RobustConnection | None = None
    publisher: RagPublisher | None = None
    trigger_dispatcher: RabbitMQTriggerDispatcher | None = None
    voice: Any = None
    voice_transcripts: VoiceTranscriptStore | None = None

    async def aclose(self) -> None:
        if self.online_eval_task is not None:
            self.online_eval_task.cancel()
        await self.llm.aclose()
        await self.tools.aclose()
        if self.rabbit_conn:
            await self.rabbit_conn.close()
        await self.db.aclose()
        close_cp = getattr(self.agent, "aclose", None)
        if close_cp:
            await close_cp()


_STATE: AppState | None = None


class _RetrieveAdapter:
    def __init__(self, service: RetrieveService) -> None:
        self.service = service

    async def retrieve(self, query: str, *, scope: dict[str, Any] | None = None):
        diag_key: str | None = None
        if isinstance(scope, dict):
            diag_key = scope.pop("_diag_key", None) or None
        resolved = None
        if scope:
            kb_ids = frozenset(scope.get("kb_ids") or [])
            tenant_id = str(scope.get("tenant_id") or "")
            resolved = RetrievalScope(
                tenant_id=tenant_id,
                kb_ids=kb_ids,
                active_version_ids=frozenset(scope.get("active_version_ids") or []),
            )
        result = await self.service.retrieve(query, scope=resolved)
        if isinstance(result, RetrievalResult) and result.diagnostics is not None:
            payload = result.diagnostics.model_dump()
            # 重排后最高分供 badcase 低分归集使用
            payload["top_score"] = max((hit.score for hit in result.hits), default=0.0)
            record_rag_diagnostics(payload)
            if diag_key:
                deposit_rag_diagnostics(diag_key, payload)
        return result


async def _build_vector_store() -> Any:
    store = MilvusVectorStore()
    try:
        store.connect()
        logger.info("milvus connected host=%s", settings.milvus_host)
        return store
    except Exception as exc:
        if settings.allow_inmemory_fallback or settings.app_env == "dev":
            logger.error(
                "milvus unavailable (%s); using InMemoryVectorStore — "
                "API and worker will NOT share index. Set ALLOW_INMEMORY_FALLBACK=false in prod.",
                exc,
            )
            return InMemoryVectorStore()
        raise RuntimeError(f"milvus required: {exc}") from exc


async def _build_object_store() -> Any:
    try:
        store = MinioObjectStore()
        logger.info("minio connected endpoint=%s", settings.minio_endpoint)
        return store
    except Exception as exc:
        if settings.allow_inmemory_fallback or settings.app_env == "dev":
            from pathlib import Path

            class _Local:
                def __init__(self) -> None:
                    self.root = Path("data/blobs")
                    self.root.mkdir(parents=True, exist_ok=True)

                async def get_bytes(self, key: str) -> bytes:
                    path = Path(key)
                    if not path.is_file():
                        path = self.root / key
                    return path.read_bytes()

                async def put_bytes(
                    self, key: str, data: bytes, content_type: str = "application/octet-stream"
                ) -> None:
                    path = self.root / key
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(data)

            logger.error("minio unavailable (%s); falling back to local data/blobs", exc)
            return _Local()
        raise RuntimeError(f"minio required: {exc}") from exc


async def get_app_state() -> AppState:
    global _STATE
    if _STATE is not None:
        return _STATE

    db = Database()
    await db.ensure_schema()
    status = PostgresStatusStore(db)
    rag_store = ProductionRagStore(db)
    await rag_store.bootstrap_legacy()
    # 提示词管理为独立能力；仅在此装配层与 Agent 端口对接
    prompts = PromptStore(db)
    await prompts.ensure_defaults(BUILTIN_PROMPT_SEEDS)
    prompt_provider = PromptStoreProvider(prompts, fallback=BuiltinPromptProvider())

    tool_store = ToolStore(db)
    skill_store = SkillStore(db)
    mcp_store = McpStore(db)
    run_store = AgentRunStore(db)
    platform_store = PlatformStore(db)
    await platform_store.ensure_legacy(tenant_id=settings.legacy_tenant_id)
    await skill_store.ensure_defaults(filesystem_skill_seeds(settings.skills_dir))
    await mcp_store.ensure_defaults(McpStore.parse_servers_json(settings.mcp_servers_json))

    usage = PostgresUsageRecorder(db)
    voice = build_voice_service()
    voice_transcripts = VoiceTranscriptStore(db)
    rate_limiter = await build_rate_limiter()
    llm = LLMGateway(rate_limiter=rate_limiter, usage_recorder=usage)

    vector_store = await _build_vector_store()
    object_store = await _build_object_store()

    # --- embedding 版本 → collection 解析（reindex 迁移期间保证不混检）---
    _versioned_stores: dict[str, Any] = {}
    _version_cache: dict[str, Any] = {"versions": {}, "resolved_at": 0.0}
    _VERSION_TTL_SECONDS = 30.0

    def _is_milvus(store: Any) -> bool:
        return isinstance(store, MilvusVectorStore)

    def _versioned_store(version: str) -> Any:
        cached = _versioned_stores.get(version)
        if cached is None:
            from rag.store.milvus_store import versioned_collection

            if not _is_milvus(vector_store):
                return vector_store
            cached = MilvusVectorStore(
                collection=versioned_collection(vector_store.collection_name, version)
            )
            _versioned_stores[version] = cached
        return cached

    async def _resolve_vector_store(scope: Any) -> Any:
        """请求涉及的所有 KB 同为某非默认版本时走隔离集合，否则主集合。"""
        if not _is_milvus(vector_store):
            return vector_store
        kb_ids = set(getattr(scope, "kb_ids", None) or [])
        tenant_id = getattr(scope, "tenant_id", None)
        if not kb_ids or not tenant_id:
            return vector_store
        import time as _time

        now = _time.monotonic()
        if now - float(_version_cache["resolved_at"]) > _VERSION_TTL_SECONDS:
            try:
                _version_cache["versions"] = await rag_store.active_embedding_versions(
                    tenant_id, kb_ids
                )
                _version_cache["resolved_at"] = now
            except Exception as exc:  # noqa: BLE001 — 版本解析失败回退主集合
                logger.warning("embedding version resolve failed: %s", exc)
                return vector_store
        versions = _version_cache.get("versions") or {}
        distinct = {versions.get(kb_id, "default") for kb_id in kb_ids} - {"default"}
        if len(distinct) == 1:
            return _versioned_store(next(iter(distinct)))
        return vector_store

    class _Dense:
        async def search(self, vector, top_k, *, scope=None):
            store = await _resolve_vector_store(scope)
            return await store.search(
                vector,
                top_k,
                tenant_id=getattr(scope, "tenant_id", None),
                kb_ids=set(getattr(scope, "kb_ids", set())),
            )

    class _Sparse:
        async def search(self, sparse, top_k, *, scope=None):
            store = await _resolve_vector_store(scope)
            return await store.sparse_search(
                sparse,
                top_k,
                tenant_id=getattr(scope, "tenant_id", None),
                kb_ids=set(getattr(scope, "kb_ids", set())),
            )

    class _Parents:
        async def hydrate(self, hits, scope):
            return await rag_store.hydrate_parent_hits(
                hits, active_version_ids=set(scope.active_version_ids)
            )

    lexical = OpenSearchLexicalStore() if settings.opensearch_url else None
    if lexical:
        await lexical.ensure_index()
    reranker = HttpReranker(settings.reranker_url) if settings.reranker_url else None

    retrieve = RetrieveService(
        dense=_Dense(),
        sparse=_Sparse(),
        embedder=llm,
        chat=llm,
        parent_hydrator=_Parents(),
        lexical=lexical,
        reranker=reranker,
    )
    hosts = [h.strip() for h in (settings.allowed_http_hosts or "").split(",") if h.strip()]
    skills = SkillRegistry(settings.skills_dir, load_filesystem=False)
    tools = ToolRegistry(
        retriever=_RetrieveAdapter(retrieve),
        allowed_http_hosts=hosts,
        skills=skills,
    )
    capability_sync = CapabilitySync(
        tools=tools,
        skills=skills,
        tool_store=tool_store,
        skill_store=skill_store,
        mcp_store=mcp_store,
    )
    await capability_sync.sync_all()
    capability_broker = CapabilityBroker()
    capability_broker.register_tool_registry(tools)
    for manifest in capability_broker.discover(include_disabled=True):
        await platform_store.upsert_capability(manifest)
    agent = AgentRuntime(llm=llm, tools=tools, skills=skills, prompt_provider=prompt_provider)
    await agent.setup_checkpointer()

    publisher = None
    trigger_dispatcher = None
    rabbit_conn = None
    try:
        rabbit_conn = await aio_pika.connect_robust(settings.rabbitmq_url)
        channel = await rabbit_conn.channel()
        exchange = await declare_topology(channel)
        publisher = RagPublisher(channel, exchange)
        trigger_dispatcher = RabbitMQTriggerDispatcher(channel)
        logger.info("rabbitmq connected")
    except Exception as exc:  # noqa: BLE001
        logger.warning("rabbitmq unavailable, document ingest enqueue disabled: %s", exc)

    _STATE = AppState(
        llm=llm,
        vector_store=vector_store,
        object_store=object_store,
        retrieve=retrieve,
        tools=tools,
        skills=skills,
        agent=agent,
        status=status,
        db=db,
        prompts=prompts,
        tool_store=tool_store,
        skill_store=skill_store,
        mcp_store=mcp_store,
        run_store=run_store,
        chat_sessions=ChatSessionStore(db),
        capability_sync=capability_sync,
        rag_store=rag_store,
        platform_store=platform_store,
        platform_metrics=PlatformMetrics(),
        capability_broker=capability_broker,
        eval_cases=EvalCaseStore(db),
        eval_runs=EvalRunStore(db),
        eval_datasets=EvalDatasetStore(db),
        online_eval=OnlineJudgeService(db, llm, EvalCaseStore(db)),
        rabbit_conn=rabbit_conn,
        publisher=publisher,
        trigger_dispatcher=trigger_dispatcher,
        voice=voice,
        voice_transcripts=voice_transcripts,
    )
    return _STATE
