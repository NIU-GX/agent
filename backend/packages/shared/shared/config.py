from __future__ import annotations

"""全局配置：从环境变量 / .env 加载，供各服务统一读取。"""

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """应用级配置：从环境变量 / .env 加载，供各服务统一读取。"""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: str = Field(default="dev", description="运行环境：dev/staging/prod")
    app_api_key: str = Field(default="dev-api-key-change-me", description="API Key 鉴权")
    log_level: str = Field(default="INFO")
    # 基础设施不可用时是否允许内存兜底（仅本地单测建议 true）
    allow_inmemory_fallback: bool = Field(default=False)
    auto_create_schema: bool = Field(
        default=False,
        description="仅开发/测试自动建表；生产必须由 Alembic 管理 schema",
    )
    api_key_pepper: str = Field(default="dev-api-key-pepper-change-me")
    legacy_tenant_id: str = "legacy"
    legacy_knowledge_base_id: str = "legacy-default"

    # --- Postgres：业务元数据 + LangGraph checkpoint ---
    postgres_host: str = "localhost"
    postgres_port: int = 5432
    postgres_user: str = "agent"
    postgres_password: str = "agent"
    postgres_db: str = "agent"

    # --- Redis：限流 / 短时缓存（不做任务队列）---
    redis_url: str = "redis://localhost:6379/0"

    # --- RabbitMQ：RAG 异步流水线 ---
    rabbitmq_url: str = "amqp://guest:guest@localhost:5672/"

    # --- MinIO：原文与解析产物 ---
    minio_endpoint: str = "localhost:9000"
    minio_access_key: str = "minioadmin"
    minio_secret_key: str = "minioadmin"
    minio_bucket: str = "agent-docs"
    minio_secure: bool = False

    # --- Milvus ---
    milvus_host: str = "localhost"
    milvus_port: int = 19530
    milvus_collection: str = "kb_chunks"
    milvus_dim: int = 1536
    milvus_collection_v2: str = "kb_chunks_v2"

    # --- RAG production controls ---
    rag_max_upload_bytes: int = 25 * 1024 * 1024
    rag_max_pdf_pages: int = 300
    rag_max_docx_uncompressed_bytes: int = 100 * 1024 * 1024
    rag_max_docx_compression_ratio: int = 100
    rag_parser_timeout_seconds: int = 90
    rag_large_parser_timeout_seconds: int = 1_800
    rag_large_stage_lease_seconds: int = 2_100
    rag_large_file_threshold_bytes: int = 8 * 1024 * 1024
    rag_large_consumer_timeout_ms: int = 2_400_000
    rag_mineru_api_url: str = ""
    rag_mineru_timeout_seconds: int = 1_800
    rag_stage_lease_seconds: int = 300
    rag_outbox_batch_size: int = 100
    rag_relevance_threshold: float = 0.35
    rag_use_query_expansion: bool = False
    opensearch_url: str = ""
    opensearch_index: str = "kb_chunks_v2"
    reranker_url: str = ""
    rag_pipeline_v2: bool = Field(
        default=True,
        description="入库流水线 V2：声明式 Stage 注册表 + 标准产物（关闭则回退旧闭包路径）",
    )
    rag_parse_quality_strict: bool = Field(
        default=False,
        description="解析质量门禁严格模式：degraded 时终止流水线而非仅标记",
    )
    rag_parse_min_chars: int = Field(default=20, ge=1, description="解析质量门禁最小文本长度")
    rag_parse_garbled_ratio_threshold: float = Field(
        default=0.4, ge=0.0, le=1.0, description="乱码字符占比阈值，超过判为 degraded"
    )
    rag_vlm_caption_enabled: bool = Field(
        default=False, description="是否调用视觉模型为图片资产生成 caption（默认关）"
    )
    rag_mineru_asset_base_url: str = Field(
        default="",
        description="MinerU 产物文件的 HTTP 根地址；配置后图片资产回存 MinIO 并可做 VLM caption",
    )
    rag_sse_diagnostics: bool = Field(
        default=False,
        description="对话 SSE 在 final 前下发可选 rag.diagnostics 事件（向后兼容，默认关）",
    )
    rag_badcase_min_top_score: float = Field(
        default=0.2,
        ge=0.0,
        le=1.0,
        description="重排最高分低于该阈值时自动归集 badcase 候选案例",
    )
    rag_badcase_dedup_hours: int = Field(
        default=24, ge=1, description="同租户+知识库+问题的 badcase 归集去重窗口（小时）"
    )
    rag_badcase_faithfulness_enabled: bool = Field(
        default=False,
        description="是否对回答做在线 faithfulness 评估并归集低分案例（默认关，成本考虑）",
    )

    # --- 在线评测（抽样 judge / 漂移告警）---
    eval_online_enabled: bool = Field(
        default=False, description="是否启用在线抽样评测后台循环（默认关）"
    )
    eval_online_interval_seconds: int = Field(
        default=3600, ge=60, description="后台循环执行间隔（秒）"
    )
    eval_online_sample_size: int = Field(
        default=10, ge=1, le=100, description="每个周期抽样的回答条数"
    )
    eval_online_window_hours: int = Field(default=24, ge=1, description="漂移检测滚动窗口（小时）")
    eval_online_drift_threshold: float = Field(
        default=0.1, gt=0.0, le=1.0, description="归一化指标的不利变化容差（超过即判漂移）"
    )
    eval_alert_webhook_url: str = Field(
        default="", description="漂移告警 webhook 地址；为空则仅记录日志"
    )

    # --- LLM：业务只连 LiteLLM Proxy（一把 Proxy sk）---
    # 厂商真 key 不在此配置，见 deploy/litellm/.env
    llm_base_url: str = "http://localhost:4000"
    llm_api_key: str = "sk-litellm-master"
    llm_chat_model: str = "gpt-4o-mini"
    llm_embed_model: str = "text-embedding-3-small"
    llm_fallback_chat_model: str = "gpt-4o-mini"

    gateway_rpm: int = 60
    gateway_tpm: int = 100_000
    gateway_circuit_fail_threshold: int = 5
    gateway_circuit_reset_seconds: float = 30.0
    embed_batch_size: int = 32
    rag_max_retries: int = 3
    rag_rerank_mode: str = Field(default="llm", description="lexical|llm")

    agent_default_strategy: str = "react"
    agent_enable_llm_routing: bool = Field(
        default=False,
        description="是否在 AUTO 路由前额外调用 LLM；关闭时使用本地启发式，避免首字延迟",
    )
    agent_max_iterations: int = 8
    agent_enable_hitl: bool = False
    agent_enable_checkpoint: bool = True
    # --- Harness：上下文预算 / 压缩 ---
    agent_context_budget: int = Field(
        default=24_000,
        ge=1024,
        description="单步 system+transcript 的 token 预算（启发式估算）",
    )
    agent_compact_threshold: float = Field(
        default=0.8,
        gt=0.0,
        le=1.0,
        description="估算超过 budget×threshold 时触发压缩",
    )
    agent_keep_recent_messages: int = Field(
        default=6,
        ge=1,
        description="压缩时逐字保留的最近消息条数",
    )
    # --- Harness：子代理 ---
    subagent_timeout_sec: float = Field(
        default=120.0,
        gt=0,
        description="spawn_subagent 子代理运行超时；超时以失败结果返回父循环",
    )
    # --- Harness：工具权限模式（工具名 → allow|ask|deny；默认 allow）---
    agent_tool_permissions: dict[str, str] = Field(
        default_factory=dict,
        description='危险工具权限映射，如 {"deploy_webhook": "ask"}',
    )
    mcp_servers_json: str = Field(
        default="[]",
        description='MCP server 列表 JSON，如 [{"name":"fs","command":"npx","args":["-y","@modelcontextprotocol/server-filesystem","/data"]}]',
    )
    skills_dir: str = Field(
        default="skills",
        description="项目级 Skills 目录（含 */SKILL.md）",
    )
    allowed_http_hosts: str = Field(
        default="",
        description="http_get 允许的主机，逗号分隔；空表示不限制（仅开发）",
    )
    web_search_provider: str = Field(
        default="tavily",
        description="联网检索提供方：tavily",
    )
    web_search_api_key: str = Field(
        default="",
        description="联网检索 API Key（Tavily）",
    )
    web_search_max_results: int = Field(
        default=5,
        ge=1,
        le=20,
        description="联网检索默认返回条数",
    )

    # --- Voice: provider key intentionally does not use LiteLLM ---
    voice_provider: str = "dashscope"
    dashscope_base_url: str = Field(default="", description="DashScope /api/v1 workspace endpoint")
    dashscope_api_key: str = ""
    voice_asr_model: str = "qwen3-asr-flash"
    voice_tts_model: str = "qwen3-tts-flash"
    voice_default_voice: str = "Cherry"
    voice_allowed_voices: str = "Cherry"
    voice_chat_max_upload_bytes: int = 25 * 1024 * 1024
    voice_chat_max_duration_seconds: int = 300
    voice_kb_max_upload_bytes: int = 100 * 1024 * 1024
    voice_kb_max_duration_seconds: int = 1_800
    voice_ffmpeg_timeout_seconds: int = 120
    voice_sensitive_words: str = ""
    voice_transcript_retention_days: int = 30

    # --- Langfuse：全链路追踪（可选；默认关闭）---
    langfuse_enabled: bool = Field(default=False, description="是否上报 Langfuse")
    langfuse_host: str = Field(default="http://localhost:3000", description="Langfuse API Host")
    langfuse_public_url: str = Field(
        default="http://localhost:3000",
        description="前端深链用的 Langfuse UI 根地址",
    )
    langfuse_public_key: str = Field(default="", description="Langfuse public key")
    langfuse_secret_key: str = Field(default="", description="Langfuse secret key")

    @property
    def postgres_dsn(self) -> str:
        """异步 SQLAlchemy / asyncpg 连接串。"""
        return (
            f"postgresql+asyncpg://{self.postgres_user}:{self.postgres_password}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )

    @property
    def postgres_dsn_sync(self) -> str:
        """同步连接串（Alembic / 部分 checkpointer 使用）。"""
        return (
            f"postgresql://{self.postgres_user}:{self.postgres_password}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )


@lru_cache
def get_settings() -> Settings:
    """进程内单例，避免重复解析环境变量。"""
    return Settings()


settings = get_settings()
