# 设计：RAG 四阶段完整实现 + 可观测性 + Eval Loop

## Context

现状骨架已具备：Outbox 驱动的 parse/chunk/embed/index 四阶段（`backend/apps/rag-worker/worker/main.py`）、MinerU/PlainText/Media 三类解析器、四种分片策略、批量向量化校验、dense+sparse 混检与 RRF。但阶段业务逻辑内联在 worker 的闭包中，产物只有 payload_ref 无统一统计与血缘；检索各步无中间诊断；Langfuse 仅覆盖 agent 层；eval 仅离线单次跑批且无回流。动机见 proposal.md「Why」。

约束：
- 前端只经 `/api/v1`；SSE 契约向后兼容
- LLM/embedding 统一走 LiteLLM Proxy（经 llm-gateway），不新增直连厂商通道
- 不引入新存储组件；Postgres/Alembic、Milvus、OpenSearch、RabbitMQ、Langfuse 沿用

## Goals / Non-Goals

**Goals:**
- 入库四阶段收敛为显式 Stage 抽象与标准产物（stats + lineage）
- 解析/分片达到"结构保持 + 结构感知"，子块可溯源到标题路径与页码
- 向量化支持 token 级批处理、sparse 可插拔、embedding 版本迁移
- 检索三路显式化、融合/多样性可配置、产出 per-stage diagnostics
- ingest 与 retrieve 全链路 Langfuse span + error_code 分类 + 控制面指标
- eval 形成离线门禁 + 在线 badcase 回流 + reindex 回归对比的闭环

**Non-Goals:** 见 proposal.md「Non-goals」。设计层面补充：不做通用工作流引擎抽象（Stage 协议仅服务 RAG）；不引入消息总线以外的调度器（Airflow 等）；不在本期实现图片向量索引。

## Decisions

### D1. Stage 协议与声明式注册（替代 worker 内联闭包）

`rag/pipeline/stages.py` 定义：

```
StageContext   = msg + 各依赖(store/vector_store/status/llm/observability) 的不可变装配
IngestStage    = Protocol { name; async run(ctx) -> StageArtifact }
StageArtifact  = { stage, status, payload_ref, stats: dict, lineage: {prev_payload_ref}, error_code?, hint? }
STAGE_REGISTRY = [ParseStage, ChunkStage, EmbedStage, IndexStage]  # 顺序即契约
```

`worker/main.py` 只保留：依赖装配 → 从注册表取 handler → 消费循环。claim/lease/timeout/replay 编排逻辑留在编排层不动。

- 备选：LangGraph 入库图 —— 状态机收益低、调试成本高，Outbox 语义反而难表达；否决。
- 迁移期行为等价：重构 PR 以现有测试（若有）+ 手工回归锁定行为，再逐阶段搬迁逻辑。

### D2. 解析结构保持

- MinerU 路径：`content_list` 已含 `page_idx` 与类型，归一化升级为 **section 树**（heading level + path + 页码区间），表格项带 HTML/行列结构。
- PlainText 路径：PDF（pypdf）无法可靠恢复结构 → 标记 `structure=fallback`，质量门禁照常；docx 继续轻量 XML 提取但按段落样式映射标题级别（不引入 python-docx 重依赖，先启发式）。
- 图片 caption：默认用文件名 + 相邻文本占位；VLM caption 作为可选增强走 llm-gateway vision 模型（开关默认关）。图片资产回存 MinIO 并在资产清单记录指针（解决现状 MinerU 临时目录问题）。
- 质量门禁 `ParseQualityGate`：空文本 / 乱码字符占比 / 最小长度三项校验，产出 `parse_quality=ok|degraded` 与 error_code；阻断与否由 `RAG_PARSE_QUALITY_STRICT` 配置。

### D3. 结构感知分片 + 可选上下文增强

- 分片入口改为：section 树优先（`molecule`/`semantic` 在 section 内部执行现有算法），`fixed` 保持全文行为不变（兼容）。
- 子块 metadata 新增：`heading_path`（如 `产品介绍 > 安装 > 环境要求`）、`page_start/page_end` 或媒体时间戳（沿用现有 media 机制）、`table_intact: bool`。
- 表格原子性：表格 atom 若 ≤ child_size 直接独立成块；> 上限时硬切并计入 stats（spec 允许）。
- Contextual enrichment：每子块生成一行上下文摘要存 `metadata.context_hint`；**向量化输入 = hint + "\n" + text，命中返回仍为原 text**，保证引用溯源不变。LLM 结果按 (content_hash, chunk_index) 缓存于 MinIO，重跑不重复计费。默认关闭（成本考虑），`ChunkOptions.contextual_enrichment: bool`。

### D4. 向量化：token 分批 + sparse 插拔 + 版本迁移

- token 计数：用 LiteLLM 的 tokenizer 工具估算，失败时退化为 `len(text)/2` 近似；`EmbeddingOptions.max_batch_tokens` 控制切批。
- 失败重试：批失败 → batch_size 减半重试至最小批（如 8 条），耗尽后整阶段失败，error_code=`embed_batch_exhausted`。
- sparse 插拔：`SparseEncoder` Protocol（`encode(text) -> dict[int,float]`），默认实现包装现有哈希 BM25；bge-m3 类学习型 sparse 未来以新实现接入，Milvus SPARSE 字段格式不变。
- 版本迁移：知识库级新增 `embedding_version` 字段；reindex 任务 = 以同一 doc_version 集合重跑 embed/index 写入新版本命名空间（Milvus collection 后缀或 partition 二选一，倾向 **collection 后缀**——隔离彻底、清理简单），完成后原子更新 kb 的 active embedding_version。检索侧按 active version 选择 collection，保证不混检。

### D5. 召回三路显式化 + 融合策略

```
RecallLeg = Protocol { name; search(...) -> list[RetrievalHit] }
LEGS      = [DenseLeg, SparseLeg, LexicalLeg]   # lexical 缺存储时自动剔除
Fusion    = RrfFusion(k) | WeightedFusion({leg: w})
```

- 三路 `asyncio.gather` + 单路 try/except：失败路标记 degraded 进 diagnostics，其余路继续（满足 rag/retrieval spec 降级场景）。
- WeightedFusion 需要 leg 内分数归一化（min-max），RRF 保持现状。
- MMR：起步用 **词项重叠近似相似度**（复用 tokenize 的 Jaccard），不回查 Milvus 向量——避免每次检索多一跳向量获取；父块分组惩罚确保跨父块分散。参数保守（λ≥0.7），默认关。

### D6. diagnostics 数据结构

```python
RetrievalDiagnostics(
  stages: [StageTiming(stage, ms, candidates_in, candidates_out)],  # rewrite/recall/fuse/rerank/mmr/context
  legs: {leg: {hits: n, degraded: bool, error_code?}},
  fusion_mode, rerank_mode_effective, mmr_enabled,
  threshold_dropped: int,
)
```

随 `RetrievalResult.diagnostics` 返回；`RetrieveOptions.diagnostics_enabled` 默认开（纯内存计时，开销可忽略），SSE 下发单独开关。

### D7. 可观测性落地方式

- Langfuse：worker 侧用 **Langfuse Python SDK 低层 client 手动 span**（trace_id=ingest job id），不用 langchain callback（入库无 LangGraph 运行时）；封装进 `rag/observe.py` adapter，未启用返回 disabled stub（沿用 `agent_core/tracing.py` 模式）。在线检索 span 挂到 agent 会话 trace：retrieve 服务接受可选 parent trace context，由调用方传入。
- 指标：**扩展现有 `GET /metrics/rag` 控制面聚合**（Postgres stage_run 已有底子，补耗时分布与 error_code 维度），另提供 Prometheus 文本格式输出端点供抓取；worker 不常驻暴露端口，指标先落库聚合——避免引入 worker 侧 prometheus 多进程模式的复杂度。
- error_code 枚举集中定义于 `shared/schemas.py`（RagErrorCode），文档随代码维护；对齐工具门禁 `ok/error_code/hint` 约定。

### D8. Eval Loop 实现

- 数据集：`rag_qa.jsonl` 行 schema 扩展 `golden_chunks: [chunk_id|heading_path]`、`query_variants: [str]`；loader 向后兼容（缺字段按 doc 级规则）。
- 指标：nDCG@k、context precision/recall 纯 Python 实现（无新依赖，放 `eval/metrics/retrieval.py`）；faithfulness / answer relevancy 复用现有 DeepEval 封装。
- 门禁：`scripts/run_eval.py --fail-under` 支持新指标名；CI mock 门禁不变，发布前 live 门禁写入 Makefile 目标。
- badcase 归集：chat 完成路径上检查条件（最高 rerank 分 < 阈值 / faithfulness 低 / 用户负反馈）→ 写 `eval_case_candidates` 表（Alembic 新表）；同问题+kb 短期去重窗口。**新增 `POST /api/v1/chat/feedback`**（👍/👎 + 可选原因）——当前无任何反馈通道，这是归集的前置。
- 标注回流：`GET/POST /api/v1/eval/cases`（列表/标注通过→追加数据集文件或入库表，带 trace 溯源）；本期 API-only，管理台 UI 后续迭代。
- reindex A/B：eval 包新增 runner——对评测集子集分别以新旧参数构建临时索引（隔离 collection）跑检索指标出差异报告；由 API 任务触发，报告落 MinIO。

## Risks / Trade-offs

- [enrichment 增加 LLM 成本与入库延迟] → 默认关；缓存按内容哈希；提示词限一行摘要
- [MMR 用词项重叠近似不如向量精确] → 参数保守、默认关闭；未来可切换向量相似度实现而不改接口
- [PDF 结构恢复受 pypdf 能力限制] → 明确 fallback 标记 + 引导用户走 multimodal/ocr 模式；不为 plain 模式引入重型解析依赖
- [Langfuse 低层 SDK 版本差异] → adapter 收敛 + disabled stub，参照 tracing.py 既有容错写法
- [双版本 reindex 存储翻倍] → collection 后缀 + 完成后保留期配置自动清理旧版本
- [diagnostics 全开带来日志量上升] → SSE 下发独立开关；span 属性只存摘要不入正文
- [重构期行为回归] → D1 迁移先等价重构再增强，每步可用 eval mock 门禁验证检索指标不退化

## Migration Plan

1. **PR1 契约重构**：Stage 协议 + 注册表 + StageArtifact 落地，行为等价（feature flag `RAG_PIPELINE_V2` 默认开，可一键回退旧闭包路径）
2. **PR2-3 阶段增强**：解析 section 树/质量门禁 → 分片 heading path/表格原子/enrichment（默认关）→ 向量化 token 批/sparse 插拔
3. **PR4 检索**：RecallLeg/Fusion/MMR/diagnostics（SSE 开关默认关）
4. **PR5 观测**：observe adapter + 指标聚合扩展 + error_code 枚举 + feedback 端点
5. **PR6 eval loop**：数据集扩展 + 新指标 + 门禁 + 归集/回流 + A/B runner
6. Alembic 迁移随对应 PR 提供（新增表/列均为增量，Milvus 仅加 optional 字段与新 collection）
7. 回滚策略：PR1 靠 flag；增强类能力均默认关；reindex 未切 active version 前可直接取消

## Open Questions

- VLM caption 的具体视觉模型与预算上限（不影响接口与 spec，实施 PR2 时定）
- 学习型 sparse 的选型（bge-m3 vs 自训权重）——接口先行，选型可在评测对比后决定
