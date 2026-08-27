# 架构说明

## 1. 分层总览

前后端与能力面分离：Web 只经 HTTP/SSE 契约访问 API；Agent 运行时在后端包内编排；Tool / MCP / Skill 统一走渐进式披露。

```mermaid
flowchart TB
  subgraph frontend [Frontend frontend/]
    SPA[Vue3 SPA]
  end
  subgraph backend [Backend backend/apps/api]
    API[FastAPI /api/v1]
    Caps[Capabilities / Broker]
    Chat[Chat SSE]
    Control[Platform Control Plane]
  end
  subgraph runtime [Agent Runtime backend/packages/agent-core]
    Intent[Intent / Capability Router]
    Strategies[CoT / ReAct / Plan-Execute / Multi-Agent]
    Broker[Capability Broker]
    Kernel[Run / Step / Action Kernel]
    Tools[ToolRegistry]
    MCP[McpToolBridge]
    Skills[SkillRegistry]
  end
  subgraph workers [Workers and Infra]
    RagWorker[rag-worker]
    PG[(Postgres)]
    MQ[RabbitMQ]
    Milvus[(Milvus)]
    MinIO[(MinIO)]
    Redis[(Redis)]
  end
  SPA -->|"REST + SSE"| API
  Caps --> Tools
  Caps --> MCP
  Caps --> Skills
  Chat --> Intent
  Control --> Kernel
  Control --> Broker
  Intent --> Strategies
  Strategies --> Tools
  Strategies --> Broker
  Broker --> Kernel
  Strategies --> Skills
  Tools --> MCP
  API --> RagWorker
  RagWorker --> MQ
  RagWorker --> Milvus
  RagWorker --> MinIO
  API --> PG
  API --> Redis
```

| 层 | 路径 | 职责 |
|----|------|------|
| **Frontend** | `frontend/` | 管理台与对话 UI；统一 `/api/v1` 客户端；渲染 SSE 时间线 |
| **Backend API** | `backend/apps/api` | 鉴权、对话 SSE、文档/Eval/用量、能力发现与 CRUD、提示词版本 |
| **Agent Runtime** | `backend/packages/agent-core` | LangGraph 策略、checkpoint、HITL、Tool/MCP/Skill |
| **RAG / Shared** | `backend/packages/{rag,shared,llm-gateway,eval}` | 检索入库、配置 Schema、网关、评测、能力 Store |
| **Worker** | `backend/apps/rag-worker` | RabbitMQ 消费者：parse → chunk → embed → index |

## 2. 前后端契约

- 前端**不**直连 Python 包；一律相对路径 `/api/v1/...`（开发 Vite 代理，生产 nginx 反代）。
- 鉴权头：`X-API-Key`。
- 对话：`POST /chat/stream`、`POST /chat/resume`，响应为 SSE：`event: {type}` + `data: ChatEvent JSON`。
- 平台控制面：`/agents`、`/capabilities`、`/policies`、`/releases`、`/runs`、`/actions`、`/triggers`；所有资源按认证主体租户过滤。
- Trigger 接收：`POST /triggers/{trigger_id}/events`；签名、时间窗口、来源和 `event_id` 校验后只创建 queued Run，长任务由队列消费者推进。
- Run 指针查询：`GET /chat/runs?session_id=`、`GET /chat/runs/{run_id}`（仅 session/run/trace/langfuse_url/status，不含 tool 轨迹）。
- **ChatEvent.type**（契约源）：`message_delta` | `thought` | `tool_call` | `tool_result` | `skill_start` | `skill_end` | `plan` | `citation` | `run_started` | `run_finished` | `run_failed` | `hitl_required` | `intent` | `agent_start` | `agent_end`
- `strategy` / `final` / `error` / `hitl` 携带 `session_id`、`run_id`、`trace_id`、`langfuse_url`。
- **能力路由**：入图前 `classify_routing` 产出 `enable_rag` / `enable_web_search` / `strategy` / `skills` / `agents`；`ChatRequest.enable_rag=null` 时由路由决定，显式 true/false 可覆盖。
- 能力发现（L0 只读，供 Chat/Agent）：
  - `GET /capabilities/tools`
  - `GET /capabilities/skills`（`?name=` 返回 L1 正文）
  - `GET /capabilities/mcp`
- 能力管理（独立 Store + CRUD，经装配层热注入 Runtime）：
  - Tools：`GET/POST /tools`，`GET/PUT/DELETE /tools/{name}`，`PATCH /tools/{name}/enabled`
  - Skills：`GET/POST /skills`，`GET/PUT/DELETE /skills/{name}`，`PATCH /skills/{name}/enabled`
  - MCP：`GET/POST /mcp`，`GET/PUT/DELETE /mcp/{name}`，`PATCH /mcp/{name}/enabled`，`POST /mcp/{name}/reconnect`
  - 边界：`ToolStore` / `SkillStore` / `McpStore`（shared）⇄ `CapabilitySync`（API 装配）⇄ `ToolRegistry` / `SkillRegistry` / `McpToolBridge`（agent-core）
   - 动态 Tool 执行体仅为 **HTTP Webhook**；内置工具只读，可启用/禁用

平台执行状态流转：

```mermaid
stateDiagram-v2
  [*] --> queued
  queued --> running
  running --> waiting_approval
  waiting_approval --> running
  running --> succeeded
  running --> failed
  running --> cancelled
  state Action {
    planned --> awaiting_approval
    awaiting_approval --> approved
    approved --> executing
    executing --> verifying
    executing --> unknown
    unknown --> verifying
    verifying --> succeeded
    verifying --> failed
  }
```
- 提示词版本（独立能力，经装配层注入 Agent）：
  - `GET /prompts` / `GET /prompts/{key}`
  - `POST /prompts/{key}/versions`（发版，默认同步激活）
  - `POST /prompts/{key}/rollback`（回退到历史版本号，保留全部版本）
  - 边界：`PromptStore`（shared）⇄ `PromptStoreProvider`（API 装配）⇄ `PromptProvider` 端口（agent-core）；Agent 默认可仅用内置 Provider 独立运行

## 3. Tool 正确性门禁（事前 / 事中 / 事后）

| 阶段 | 机制 | 落点 |
|------|------|------|
| **事前** | 渐进披露缩小工具面；schema 含 `required` / `minLength` / `additionalProperties:false`；ReAct system 含工具调用规范 | `ToolRegistry` L0/L1、`prompts.react.system`、路由解锁 |
| **事中** | `call()` 前：启用/解锁可见性 → JSON Schema 参数校验 → `call_id` 幂等缓存；非法 JSON 在 reason 节点直接回灌 | `agent_core/tools/guard.py`、`ToolRegistry.call`、`strategies/react.py` |
| **事后** | 结果契约 `ok` 归一；空检索/空搜索打 `warning`；业务库只存 Langfuse 指针，轨迹正文在 Langfuse | `normalize_result`、`agent_runs`、Langfuse |

可修复错误统一结构：`ok=false` + `error_code` + `fixable` + `hint`（如 `invalid_args` / `tool_locked`），供模型改参重试。

## 3.1 Tool / MCP / Skill 渐进式披露

```mermaid
flowchart LR
  L0["L0 Catalog\nname + description"] --> L1["L1 Activate\nfull schema / SKILL body"]
  L1 --> L2["L2 Execute\ncall / scripts"]
```

| 层 | Tool | MCP | Skill |
|----|------|-----|-------|
| L0 | name + 一行描述进系统提示 | server + tool 名 | Store 中启用 Skill 的 name/description |
| L1 | 解锁后暴露完整 OpenAI function schema | 解锁后暴露完整 schema | `activate_skill` 注入正文并解锁声明的 tools/mcp |
| L2 | `ToolRegistry.call`（含 Webhook） | `McpToolBridge.call` | 可选 `scripts/`（需文件系统 path） |

- **Core 工具**（始终 L1，可禁用）：`retrieve`、`calculator`。`retrieve` 在 tool 层读取 `state.enable_rag`，为 false 时跳过。
- **Optional / Webhook / MCP**：默认仅 L0；经 Skill 激活或元工具解锁后进入 LLM `tools=`。含 `http_get`、`web_search`（Tavily，需 `WEB_SEARCH_API_KEY`）。
- **ReAct 元工具**（始终 L1）：`list_skills`、`activate_skill`、`list_tools`。
- **持久化**：Postgres（`capability_tools` / `capability_skills` / `capability_mcp_servers`）为运行时源；写操作经 `CapabilitySync` 热注入。
- **种子**：首次启动从 `skills/*/SKILL.md`（`SKILLS_DIR`）与 `MCP_SERVERS_JSON` 导入，已存在不覆盖；之后以 DB 为准。种子含 `kb-qa` / `calc-assist` / `web-research`。
- **Webhook Tool**：CRUD 存 URL/headers/schema；调用时 `httpx` POST JSON arguments。

## 4. 技术选型

| 决策 | 理由 |
|------|------|
| LangGraph | CoT/ReAct/Plan-Execute/Multi-Agent，checkpoint / HITL |
| RabbitMQ | 入库工作队列，DLX / 重试 |
| Milvus | dense + sparse Hybrid + RRF |
| Postgres | 文档/Job/用量/提示词版本/能力 CRUD + LangGraph checkpoint |
| Redis | 网关分布式限流 |
| MinIO | 原文与解析产物 |
| Vue3 SPA | 管理台与对话 SSE |
| FastAPI | 异步 API，与 Python Agent 生态一致 |

## 5. Agent 策略范式

1. **CoT**：检索一次后显式推理；可附带预激活 Skill 正文
2. **ReAct**：Thought→Action→Observation；元工具 + 渐进解锁；`max_iterations` + 重复工具检测
3. **Plan-and-Execute**：Planner 生成带 `depends_on` 的任务 DAG；依赖满足的 executor 用 LangGraph `Send` 并行执行，完成后解锁后继任务；可 HITL；executor 走 `ToolRegistry.call` 与当前 unlocked
4. **Multi-Agent**：Supervisor 用 LangGraph `Send` **并行 fan-out** 到 `rag` / `web` / `calc` 专员（按路由子集）→ 等待齐后 **fan-in** Synthesizer → Critic；SSE 发 `agent_start` / `agent_end`

企业可控：限步、checkpoint、HITL、SSE 可观测、Critic、能力路由。

## 6. RAG 异步解耦

API 上传时将原文件写入 MinIO，Postgres 保存文档版本、文件大小和不可变的入库策略；Outbox 只发布对象引用和策略快照。
Worker 的阶段转移仍由 Outbox 事务创建，消费成功只 ack 当前消息，因此重复投递、消费者重启和人工重放不会跳过阶段。

```mermaid
flowchart LR
  U[Upload] --> O[MinIO raw object]
  O --> OB[Postgres Outbox]
  OB --> S[rag.parse.small]
  OB --> L[rag.parse.large]
  S --> P[Parser]
  L --> P
  P --> C[rag.chunk]
  C --> E[rag.embed]
  E --> I[rag.index]
  I --> V[Milvus and OpenSearch]
```

- `rag.parse.small` 处理常规文件；`rag.parse.large` 按 `RAG_LARGE_FILE_THRESHOLD_BYTES` 路由，使用 lazy queue、`prefetch=1`、更长的 worker timeout 与数据库 lease。两队列都不设置消息 TTL。
- **阶段契约（V2）**：四阶段实现收敛到 `rag/pipeline/stages.py` 的 `IngestStage` 注册表，每阶段产出标准 `StageArtifact`（payload 指针 + 统计 + 血缘），随 `complete_stage` 落库（`ingest_stage_runs.stats_json / prev_payload_ref / duration_ms / error_code`）。`GET /api/v1/documents/versions/{id}/lineage` 可查全链路血缘。失败统一经 `classify_exception` 归类 `RagErrorCode`（见 §8.1 错误码表）。
- `text` 走本地轻量解析（docx 按段落样式启发式映射标题级别；其余标记 `structure=fallback`）；`multimodal` 与 `ocr` 经 `RAG_MINERU_API_URL` 调用 MinerU FastAPI，content_list 归一化为 **section 树**（heading level/path + 页码区间），表格保留结构化 HTML。图片资产可配置 `RAG_MINERU_ASSET_BASE_URL` 回存 MinIO 并可选 VLM caption（`RAG_VLM_CAPTION_ENABLED`）。解析质量门禁（空文本/乱码率/最小长度）产出 `parse_quality=degraded` 标记；`RAG_PARSE_QUALITY_STRICT=true` 时阻断流水线。
- 切分优先走 section 树区块（`fixed` 保持全文行为）：子块携带 `heading_path` 与页码定位；表格原子性（超限硬切计入 `table_split_count`）；双向冗余保留。可选上下文增强 `contextual_enrichment` 为子块生成一行摘要前置到向量化输入（命中返回仍为原文本，溯源不变；默认关）。
- 向量化按 **token 总量**切批（LiteLLM tokenizer，退化 len/2 近似），批次失败自动减半重试至最小批（耗尽报 `embed_batch_exhausted`）；sparse 经 `SparseEncoder` 协议插拔（默认哈希 BM25）。**embedding 版本迁移**：`POST /knowledge-bases/{kb_id}/reindex` 克隆活跃文档版本从 parse 全量重跑，向量写入隔离 collection（`{base}__{version}` 命名），全部就绪后 `reindex/activate` 单事务切换生效版本；迁移期间检索始终读取单一集合不混检。

`POST /knowledge-bases/{kb_id}/documents` 支持 multipart 字段：`parse_mode`（`text|multimodal|ocr`）、`parse_language`、`chunk_strategy`（`fixed|semantic|model|molecule`）、`child_chunk_size`、`parent_chunk_size`、`overlap_before`、`overlap_after` 与 `embedding_model`。策略会随入库任务持久化，重试和 replay 不会回退为默认值。

Retrieve：rewrite → recall(dense/sparse/lexical 三路并行，单路降级) → fuse(RRF 默认 / 加权可选) → rerank(三级回退) → MMR(默认关) → context。每次检索产出 `RetrievalDiagnostics`（各阶段耗时/候选数/降级腿/阈值过滤数），SSE 在 final 前可下发 `rag.diagnostics` 事件（`RAG_SSE_DIAGNOSTICS` 开关，向后兼容）。

## 7. 网关与 Eval

业务 `LLMGateway` 经 LiteLLM SDK 调用 **LiteLLM Proxy**（一把 `LLM_API_KEY` / `LITELLM_MASTER_KEY`）；
厂商真密钥只配在 Proxy（`deploy/litellm/config.yaml` + 环境变量）。
网关层另做 Redis 限流、熔断、fallback、用量落库。
Eval：Retrieval → Generation（**DeepEval** Faithfulness / AnswerRelevancy）→ Trajectory
（工具/技能轨迹；可选 DeepEval ToolCorrectness）。评判 LLM 经业务 `LLMGateway` → LiteLLM Proxy。
CLI：`scripts/run_eval.py --mode mock|live`；CI 仅跑 mock + 阈值门禁（不调 DeepEval LLM）。

**Eval Loop 闭环**：
- 检索指标扩展 nDCG@k 与 chunk 级 context precision/recall；数据集支持 `golden_chunks`（chunk/heading_path 标注）与 `query_variants`（问法变体逐个评测取均值），旧格式兼容。
- **badcase 归集**：用户负反馈（`POST /api/v1/chat/feedback`）与重排最高分低于 `RAG_BADCASE_MIN_TOP_SCORE` 自动写入 `eval_case_candidates` 表（同租户+库+问题按 `RAG_BADCASE_DEDUP_HOURS` 窗口去重；faithfulness 在线触发由开关控制默认关）。
- **标注回流**：`GET/POST /api/v1/eval/cases` 审核（approve 带 golden_chunks）；批准案例经 `GET /api/v1/eval/dataset` 合并进离线数据集并携带 provenance（trace/session/reviewer）。`POST /eval/runs` 检索跑批自动合并 DB 已批准案例。
- **参数变更回归**：`eval/runners/reindex_ab.py` 对同一数据集对比新旧参数检索指标（含退化样本明细），报告可落对象存储；发布前 live 门禁用 `make eval-live-gate`。

## 8. Observability（Langfuse）

本地自托管 Langfuse v3（`deploy/langfuse/`，与主 Compose 隔离）。
`LANGFUSE_ENABLED=true` 时，`AgentRuntime.run_stream` 经 Langfuse CallbackHandler 上报
LangGraph LLM / tool span。

**RAG 链路观测（rag/observe.py）**：
- 入库：worker 为每个 job 建一条 trace（trace_id=job_id），四阶段各一个 span，属性带阶段统计摘要与 error_code；未启用 Langfuse 时为零开销 stub。
- 在线检索：final 时以会话 trace_id 挂 `rag.retrieve` 子 span（阶段耗时摘要 + 降级腿标记）。
- 控制面指标：`GET /api/v1/metrics/rag` 聚合各阶段成败/平均耗时/错误分类维度与队列深度；`GET /api/v1/metrics/rag/prometheus` 提供 Prometheus 文本格式抓取端点。

### 8.1 RAG 错误码表（shared/schemas.RagErrorCode）

| 分类 | 含义 | hint |
|------|------|------|
| parse_unsupported_format | 文件类型不支持 | 换类型或 multimodal/ocr |
| parse_empty_text | 无可提取文本 | 扫描件走 ocr |
| parse_quality_degraded | 乱码率/长度门禁未过 | 检查源文件 |
| chunk_input_limit_exceeded | 分片输入超限 | 调整块大小参数 |
| embed_dim_mismatch | 维度与索引契约不符 | 校对 milvus_dim 与模型 |
| embed_input_limit_exceeded | 超模型输入上限 | 调小 child_chunk_size |
| embed_batch_exhausted | 减半重试耗尽 | replay 该 job |
| retrieval_leg_degraded | 召回单路降级 | 检查对应存储可用性 |
| infra_timeout / infra_error | 基础设施超时/未知 | 运维介入 |

新增分类必须同步本表与枚举文档注释。

## 9. 部署

Compose 拉起全栈（含 `litellm` 服务，`:4000`）；Helm 提供 api/worker/web/litellm、探针、HPA（worker）。
生产关闭内存兜底，强制 API Key。`make langfuse-up` 可选拉起追踪栈。
