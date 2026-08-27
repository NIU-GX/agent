"""跨服务共享的 Pydantic Schema（API 入参/出参、Job 载荷等）。"""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


class DocumentStatus(str, Enum):
    """文档入库状态机（与 RabbitMQ 阶段一一对应）。"""

    UPLOADED = "uploaded"
    PARSING = "parsing"
    CHUNKING = "chunking"
    EMBEDDING = "embedding"
    INDEXING = "indexing"
    READY = "ready"
    FAILED = "failed"
    TOMBSTONED = "tombstoned"


class AgentStrategy(str, Enum):
    """Agent 推理策略：企业常见范式 + 多 Agent + 自动路由。"""

    COT = "cot"
    REACT = "react"
    PLAN_EXECUTE = "plan_execute"
    MULTI_AGENT = "multi_agent"
    AUTO = "auto"


class RagStage(str, Enum):
    """RAG 入库流水线阶段名（对应 RabbitMQ 队列后缀）。"""

    PARSE = "parse"
    CHUNK = "chunk"
    EMBED = "embed"
    INDEX = "index"


class RagErrorCode(str, Enum):
    """RAG 链路统一错误分类（对齐工具门禁 ok/error_code/hint 约定）。

    新增分类必须同步更新 docs/architecture.md 的错误码表。
    """

    # --- 解析 ---
    PARSE_UNSUPPORTED_FORMAT = "parse_unsupported_format"
    PARSE_EMPTY_TEXT = "parse_empty_text"
    PARSE_QUALITY_DEGRADED = "parse_quality_degraded"
    PARSE_UPSTREAM_FAILED = "parse_upstream_failed"
    # --- 分片 ---
    CHUNK_SEGMENTER_FAILED = "chunk_segmenter_failed"
    CHUNK_INPUT_LIMIT_EXCEEDED = "chunk_input_limit_exceeded"
    # --- 向量化 ---
    EMBED_DIM_MISMATCH = "embed_dim_mismatch"
    EMBED_INPUT_LIMIT_EXCEEDED = "embed_input_limit_exceeded"
    EMBED_BATCH_EXHAUSTED = "embed_batch_exhausted"
    # --- 检索 ---
    RETRIEVAL_LEG_DEGRADED = "retrieval_leg_degraded"
    RETRIEVAL_ALL_LEGS_FAILED = "retrieval_all_legs_failed"
    # --- 基础设施（跨阶段兜底）---
    INFRA_TIMEOUT = "infra_timeout"
    INFRA_STORAGE_UNAVAILABLE = "infra_storage_unavailable"
    INFRA_ERROR = "infra_error"


#: 每类错误的修复提示；无法修复的返回 None。
RAG_ERROR_HINTS: dict[RagErrorCode, str] = {
    RagErrorCode.PARSE_UNSUPPORTED_FORMAT: "使用受支持的文件类型，或切换 parse_mode=multimodal/ocr",
    RagErrorCode.PARSE_EMPTY_TEXT: "文件无可提取文本；扫描件请使用 ocr 模式",
    RagErrorCode.CHUNK_INPUT_LIMIT_EXCEEDED: "调大 child_chunk_size 或减小 parent_chunk_size",
    RagErrorCode.EMBED_DIM_MISMATCH: "embedding 维度与索引契约不符；检查 milvus_dim 与模型配置",
    RagErrorCode.EMBED_INPUT_LIMIT_EXCEEDED: "调小 child_chunk_size 或提高 max_input_chars",
    RagErrorCode.EMBED_BATCH_EXHAUSTED: "embedding 服务持续失败；稍后 replay 该 job",
}


class MediaPublishMode(str, Enum):
    AUTO = "auto"
    MANUAL = "manual"


class ChatRequest(BaseModel):
    """对话请求。"""

    message: str = Field(..., min_length=1, description="用户问题")
    agent_id: str | None = Field(
        default=None,
        min_length=1,
        max_length=128,
        description="可选 Agent ID；提供后按当前调用方选择 active Release",
    )
    session_id: str | None = Field(default=None, description="会话 ID，用于 checkpoint")
    strategy: AgentStrategy = Field(
        default=AgentStrategy.AUTO,
        description="cot | react | plan_execute | multi_agent | auto",
    )
    enable_rag: bool | None = Field(
        default=None,
        description="是否启用知识库检索；null 表示由意图路由决定",
    )
    skills: list[str] = Field(
        default_factory=list,
        description="会话级预激活的 skill 名称（L1）",
    )
    knowledge_base_ids: list[str] | None = Field(
        default=None,
        description="可选 KB 范围；必须是当前 API Key 已授权 KB 的子集",
    )


class KnowledgeBaseCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=256)
    media_publish_mode: MediaPublishMode = MediaPublishMode.AUTO


class Citation(BaseModel):
    """回答引用片段，强制可追溯。"""

    chunk_id: str
    doc_id: str
    source: str
    text: str
    score: float = 0.0


class ChatEventType(str, Enum):
    """SSE 事件模型 v2：按运行生命周期语义建模（破坏性重设计，无旧类型兼容层）。

    - run_started / run_finished / run_failed / hitl_required：运行级事件，由 runtime 层产出
    - 其余过程事件由 harness/events 投影器从 transcript 增量单点产出
    """

    RUN_STARTED = "run_started"
    THOUGHT = "thought"
    PLAN = "plan"
    TOOL_CALL = "tool_call"
    TOOL_RESULT = "tool_result"
    AGENT_STARTED = "agent_started"
    AGENT_FINISHED = "agent_finished"
    CITATION = "citation"
    MESSAGE_DELTA = "message_delta"
    CONTEXT_COMPACTED = "context_compacted"
    RUN_FINISHED = "run_finished"
    RUN_FAILED = "run_failed"
    HITL_REQUIRED = "hitl_required"


#: tool_call/tool_result 以 call_id（LLM 返回的 tool_call id）关联，并行执行下消费端凭 id 配对
V2_EVENT_TYPES: frozenset[str] = frozenset(t.value for t in ChatEventType)


class ChatEvent(BaseModel):
    """SSE 事件载荷（前端按 type 渲染时间线）。

    v2 载荷约定：
    - run_started: run_id/session_id/thread_id/strategy/routing/activated_skills/trace_id/langfuse_url
    - thought: text；plan: steps
    - tool_call: call_id/name/arguments(/agent)；tool_result: call_id/name/ok(/error_code/agent)
    - agent_started / agent_finished: agent/goal(/ok)
    - citation: citations；message_delta: text
    - context_compacted: before/after/dropped_messages
    - run_finished: status/answer/citations/plan_steps/usage{prompt_tokens,completion_tokens,steps,compactions}/run_id/trace_id/langfuse_url
    - run_failed: message/run_id/trace_id；hitl_required: kind/payload/run_id/trace_id
    """

    type: str = Field(
        ...,
        description=(
            "run_started|thought|plan|tool_call|tool_result|agent_started|agent_finished|"
            "citation|message_delta|context_compacted|run_finished|run_failed|hitl_required"
        ),
    )
    data: dict[str, Any] = Field(default_factory=dict)


class VoiceSynthesisRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=20_000)
    voice: str | None = None


class VoiceTranscriptOut(BaseModel):
    transcript_id: str
    text: str
    duration_ms: int = 0
    segments: list[dict[str, Any]] = Field(default_factory=list)
    model: str | None = None


class VoiceOptionsOut(BaseModel):
    default_voice: str
    voices: list[str]


class AgentRunOut(BaseModel):
    """业务侧 run 登记：状态机 + 度量；完整轨迹正文在 Langfuse。"""

    run_id: str
    session_id: str
    trace_id: str | None = None
    langfuse_url: str | None = None
    strategy: str | None = None
    status: str = "running"
    steps: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    compactions: int = 0
    error: str | None = None
    tenant_id: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    ended_at: datetime | None = None


class DocumentOut(BaseModel):
    """文档列表/详情返回。"""

    id: str
    filename: str
    status: DocumentStatus
    error_message: str | None = None
    chunk_count: int = 0
    created_at: datetime
    updated_at: datetime


class JobOut(BaseModel):
    """异步入库任务进度。"""

    id: str
    doc_id: str
    stage: RagStage | str
    status: str
    attempt: int = 0
    error_message: str | None = None
    updated_at: datetime


class UsageRecord(BaseModel):
    """网关用量记账（简化版）。"""

    model: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    cost_usd: float = 0.0
    request_id: str | None = None
    created_at: str | None = None


class PromptVersionCreate(BaseModel):
    """发布新提示词版本。"""

    content: str = Field(..., min_length=1, description="提示词正文")
    change_note: str | None = Field(default=None, description="变更说明")
    created_by: str | None = Field(default=None, description="操作者")
    activate: bool = Field(default=True, description="是否立即激活为当前版本")


class PromptRollbackRequest(BaseModel):
    """回退到指定历史版本号。"""

    version: int = Field(..., ge=1, description="目标版本号")


class WebhookToolCreate(BaseModel):
    """创建 HTTP Webhook 工具。"""

    name: str = Field(..., min_length=1, max_length=128)
    description: str = Field(default="")
    parameters: dict[str, Any] = Field(
        default_factory=lambda: {"type": "object", "properties": {}},
        description="OpenAI function parameters JSON Schema",
    )
    webhook_url: str = Field(..., min_length=1, max_length=2048)
    webhook_method: str = Field(default="POST")
    webhook_headers: dict[str, Any] = Field(default_factory=dict)
    timeout_sec: float = Field(default=30.0, gt=0, le=300)
    tier: str = Field(default="optional")
    enabled: bool = Field(default=True)


class WebhookToolUpdate(BaseModel):
    """更新 Webhook 工具（仅可变字段）。"""

    description: str | None = None
    parameters: dict[str, Any] | None = None
    webhook_url: str | None = Field(default=None, max_length=2048)
    webhook_method: str | None = None
    webhook_headers: dict[str, Any] | None = None
    timeout_sec: float | None = Field(default=None, gt=0, le=300)
    tier: str | None = None
    enabled: bool | None = None


class SkillCreate(BaseModel):
    """创建 Skill。"""

    name: str = Field(..., min_length=1, max_length=128)
    description: str = Field(default="")
    body: str = Field(default="")
    tools: list[str] = Field(default_factory=list)
    mcp: list[str] = Field(default_factory=list)
    enabled: bool = Field(default=True)


class SkillUpdate(BaseModel):
    """更新 Skill。"""

    description: str | None = None
    body: str | None = None
    tools: list[str] | None = None
    mcp: list[str] | None = None
    enabled: bool | None = None


class McpServerCreate(BaseModel):
    """创建 MCP Server 配置。"""

    name: str = Field(..., min_length=1, max_length=128)
    command: str = Field(..., min_length=1, max_length=512)
    args: list[Any] = Field(default_factory=list)
    env: dict[str, Any] = Field(default_factory=dict)
    enabled: bool = Field(default=True)


class McpServerUpdate(BaseModel):
    """更新 MCP Server 配置。"""

    command: str | None = Field(default=None, max_length=512)
    args: list[Any] | None = None
    env: dict[str, Any] | None = None
    enabled: bool | None = None


class EnabledPatch(BaseModel):
    """通用启用/禁用。"""

    enabled: bool


class ReindexRequest(BaseModel):
    """embedding 模型迁移：全量重嵌并写入隔离版本集合。"""

    model: str = Field(..., min_length=1, description="目标 embedding 模型名（经 LiteLLM Proxy）")
    version: str = Field(
        ...,
        min_length=1,
        max_length=64,
        pattern=r"[A-Za-z0-9_.\-]+",
        description="目标版本标识（用于隔离 collection 命名；不能为 default）",
    )
