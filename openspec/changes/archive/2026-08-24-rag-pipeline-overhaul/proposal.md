# RAG 链路重构：四阶段完整实现 + 可观测性 + Eval Loop

## Why

当前 RAG 链路"骨架完整、脏肉模糊"：入库四阶段（parse/chunk/embed/index）虽有 Outbox 编排，但阶段实现分散在 worker 闭包里、缺乏统一的阶段契约与质量校验；检索链路各步（rewrite/recall/fuse/rerank/hydrate）没有中间诊断数据，出问题无法定位是哪个环节退化；Langfuse 只覆盖 agent 层，RAG 入库与在线检索不可观测；Eval 只有离线 Hit@k/Recall@k/MRR 单次跑批，没有从线上回流 badcase 的闭环。随着知识库规模与文档类型增长，检索质量无法度量、无法回归、无法持续优化。

## What Changes

### 阶段契约与链路清晰化
- 定义统一 `IngestStage` 协议（输入/输出产物 schema、幂等键、指标上报点），worker 四阶段改为声明式注册，`worker/main.py` 只做编排不再内联业务逻辑
- 每个阶段产出标准化的 `StageArtifact`（含 lineage：doc_version → 阶段 → 产物指针 → 统计），落 MinIO + Postgres

### 解析（Parse）增强
- 结构保持解析：Markdown 输出保留标题层级树（heading path），表格转 HTML/结构化表示，图片提取并生成 caption（VLM 可选）
- 解析质量门禁：空文本/乱码率/截断检测，不达标标记 `parse_quality=degraded` 并可配置阻断

### 分片（Chunk）增强
- 基于 section 树的结构感知分片：子块携带 heading path 与页码定位；表格原子性（不跨块）
- 子块上下文增强（contextual enrichment）：为每个子块生成一行 LLM 上下文摘要前置（可选开关，默认关）
- 分片质量统计：块长分布、超限率、表格拆分数写入 StageArtifact

### 向量化（Embed）增强
- dense + sparse 双向量统一由 embedding 配置驱动；sparse 支持可插拔（哈希 BM25 / 学习型 sparse 如 bge-m3）
- embedding 模型版本管理：元数据记录 model+dim，模型升级触发全量重嵌任务（reindex job），新旧版本隔离
- 批处理自适应：按 token 数而非条数分批，失败批次自动降批量重试

### 召回（Retrieve）增强
- 三路召回显式化：dense / sparse(Milvus) / lexical(OpenSearch BM25)，融合支持 RRF 与加权两种模式
- rerank 后可选 MMR 多样性去重；上下文构建保持现有 untrusted 包裹契约
- `RetrievalResult` 新增 `diagnostics`（每阶段耗时、候选数、过滤数、融合得分分布），供 SSE 下发与评测使用

### 可观测性
- ingest：每阶段向 Langfuse 上报 span（trace_id = ingest job），Prometheus 指标（阶段耗时/失败率/队列深度/块计数），失败带 error_code 分类
- retrieve：单次检索一个 trace，per-stage span + diagnostics；SSE 在 `final` 前新增可选 `rag.diagnostics` 事件字段（向后兼容）

### Eval Loop
- 离线：rag_qa 数据集扩展 chunk 级 golden 与中文问法变体；指标扩展 nDCG@k、context precision/recall、faithfulness、answer relevancy；阈值门禁接入 CI（mock）与发布前 live 门禁
- 在线闭环：生产低分/badcase 自动归集（低 rerank 分数、faithfulness 低、用户负反馈）→ Langfuse 导出 → 标注队列 → 回流离线数据集
- 参数变更回归：embedding/分片参数变更时提供 reindex A/B 对比 eval 任务

## Capabilities

### New Capabilities
- `rag/ingest`: 入库流水线四阶段（parse/chunk/embed/index）的阶段契约、各阶段行为要求与产物/lineage 规范
- `rag/retrieval`: 在线召回链路（rewrite/recall/fuse/rerank/diversify/context）行为要求与 diagnostics 输出
- `rag/observability`: RAG 入库与检索的可观测性要求（span、metrics、error_code 分类、SSE diagnostics 事件）
- `rag/eval-loop`: 离线评测指标/门禁与在线 badcase 回流闭环的行为要求

### Modified Capabilities

（无 —— openspec/specs/ 目前为空，本变更全部以新增能力呈现）

## Impact

- **代码**：`backend/packages/rag/`（pipeline/ingest/parsing/chunking/embedding/retrieve 全量重构）、`backend/apps/rag-worker/`（编排简化）、`backend/packages/eval/`（指标扩展）、`backend/apps/api/app/api/v1/chat.py`（SSE diagnostics）、`eval_api.py`（回流端点）、`shared/config.py`（新配置项）
- **API/SSE 契约**：**无破坏性变更**。上传表单参数全部保留；新增均为可选字段——SSE 新增 `rag.diagnostics` 事件（前端不消费则忽略）；`GET /api/v1/documents` 返回项新增只读统计字段；新增 `/api/v1/eval/*` 回流与 reindex 对比端点
- **依赖**：新增 `prometheus-client`（或复用 api 已有 metrics 设施）；Langfuse Python SDK 已存在，补 OTel span 用法；不引入新存储组件
- **基础设施**：Milvus/OpenSearch schema 不变；Postgres 新增 stage_artifact/eval_case 表迁移（Alembic）

## Non-goals

- 不做多模态向量检索（图片 embedding 入库索引），本期图片仅存 caption 文本参与检索
- 不替换 Milvus/OpenSearch/RabbitMQ 选型，不改 Outbox 总体编排模式
- 不改 agent 策略层（CoT/ReAct 等）与 Tool 门禁机制
- 不做跨租户的检索联邦或权限模型变更（沿用 tenant/kb 过滤现状）
- 在线标注平台不自建 UI，复用管理台最小改动（标注队列先走 API + 导出）
