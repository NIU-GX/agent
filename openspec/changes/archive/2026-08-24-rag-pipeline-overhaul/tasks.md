# Tasks: RAG 链路重构

按 design.md Migration Plan 的 PR 顺序组织；每个任务含验证方式。

## 1. 契约重构（PR1，行为等价）

- [x] 1.1 新建 `rag/pipeline/stages.py`：`StageContext` / `IngestStage` Protocol / `StageArtifact`（stats+lineage）/ `STAGE_REGISTRY`，并定义 `RAG_PIPELINE_V2` 配置开关。验证：单元测试导入注册表断言四阶段顺序与产物 schema 字段完整（tests/test_rag_pipeline_stages.py）
- [x] 1.2 将现有 run_parse/run_chunk/run_embed/run_index 逻辑搬迁为四个 Stage 类，worker/main.py 改为装配 + 注册表分发，claim/lease/timeout 编排保持不变。验证：现有 worker 相关测试全绿（Compose 冒烟归并至 8.2 端到端走查）
- [x] 1.3 StageArtifact 落库：Alembic 迁移新增阶段产物统计/血缘列，complete_stage 写入 stats 与 prev_payload_ref；新增 GET /documents/versions/{id}/lineage 血缘查询。验证：tests/test_rag_pipeline_stages.py + 迁移 up/down 列定义对称

## 2. 解析增强（PR2）

- [x] 2.1 MinerU 归一化升级为 section 树（heading level/path、page_idx 区间），表格保留结构化表示；资产图片回存 MinIO 并记录指针。验证：tests/test_rag_parsing_v2.py 断言 heading path、页码区间与 object_key 指针
- [x] 2.2 PlainText 路径输出 `structure=fallback` 标记与启发式 docx 标题级别映射。验证：tests/test_rag_parsing_v2.py docx heading→markdown 与无标题 fallback 用例
- [x] 2.3 实现 ParseQualityGate（空文本/乱码率/最小长度）与 `RAG_PARSE_QUALITY_STRICT` 配置、error_code 分类。验证：tests/test_rag_parsing_v2.py 空/乱码 degraded 与 strict 阻断用例
- [x] 2.4 VLM 图片 caption 可选增强（llm-gateway vision，默认关）。验证：tests/test_rag_parsing_v2.py 关闭零请求 / 开启写入 caption 元数据

## 3. 分片增强（PR3）

- [x] 3.1 分片入口改为 section 树优先（fixed 保持全文行为），子块 metadata 写入 heading_path/page 定位。验证：tests/test_rag_chunking_v2.py 多级标题用例
- [x] 3.2 表格原子性：≤child_size 表格独立成块，超限硬切计入 stats.table_split_count。验证：tests/test_rag_chunking_v2.py 表格用例
- [x] 3.3 Contextual enrichment：`ChunkOptions.contextual_enrichment` 开关（默认关）、hint 缓存、向量化输入拼 hint 而命中返回原 text。验证：tests/test_rag_chunking_v2.py + Vectorizer 输入捕获用例

## 4. 向量化增强（PR3）

- [x] 4.1 token 级分批（LiteLLM tokenizer，退化 len/2 近似）+ 失败减半重试至最小批，error_code=embed_batch_exhausted。验证：tests/test_rag_embedding_v2.py 覆盖切批、降级恢复、耗尽三场景
- [x] 4.2 抽象 SparseEncoder Protocol，默认实现包装哈希 BM25，Milvus 写入格式不变。验证：tests/test_rag_embedding_v2.py 新旧等价回归用例
- [x] 4.3 embedding 版本迁移：kb 级 embedding_version 字段、reindex 写隔离 collection（后缀命名）、克隆四阶段后 cutover 单事务切换；检索侧按 KB 版本解析集合（deps TTL 缓存）。验证：tests/test_rag_embedding_migration.py 全生命周期用例（旧版本保留期清理任务归入 8.x 运维项）

## 5. 检索链路（PR4）

- [x] 5.1 重构 RetrieveService 为 RecallLeg 列表（dense/sparse/lexical）+ 单路 try/except 降级标记。验证：tests/test_rag_retrieval_v2.py lexical 抛错仍返回且 legs.lexical.degraded=true
- [x] 5.2 Fusion 策略接口（RrfFusion 默认 / WeightedFusion 含 leg 内 min-max 归一化）。验证：tests/test_rag_retrieval_v2.py 加权归一化断言
- [x] 5.3 MMR 多样性（词项重叠近似 + 父块分组惩罚，默认关）。验证：tests/test_rag_retrieval_v2.py 父块分散与 λ=1 退化用例
- [x] 5.4 RetrievalDiagnostics 结构与各阶段计时埋点接入 RetrieveService。验证：tests/test_rag_retrieval_v2.py 断言 rewrite/recall/fuse/rerank/context 与 legs 全字段
- [x] 5.5 chat.py SSE 新增可选 `rag.diagnostics` 事件（ContextVar 记录 + final 前注入，RAG_SSE_DIAGNOSTICS 开关默认关）。验证：关闭时不产出事件、既有序列不变；注入逻辑见 _maybe_diagnostics_event

## 6. 可观测性（PR5）

- [x] 6.1 `rag/observe.py` Langfuse adapter：worker ingest job trace（trace_id=job_id）+ 阶段 span + 属性摘要，未启用零开销 stub。验证：tests/test_rag_observability.py stub 全链路不抛错且入库阶段照常执行
- [x] 6.2 在线检索 span 挂会话 trace（chat.py final 时以 trace_id 挂 rag.retrieve 子 span，尽力而为）。验证：record_retrieval_span 关闭态返回 False；开启路径经 record_retrieval_span 尽力上报
- [x] 6.3 RagErrorCode 枚举集中至 shared/schemas.py（含 hint 目录），RAG 链路全部经 classify_exception/StageError 分类（工具门禁的既有独立错误码目录不在本变更范围）。验证：grep 确认 RAG 路径无新增裸错误码字符串
- [x] 6.4 扩展 `GET /metrics/rag` 聚合（阶段成败/平均耗时/error_code 维度）+ `GET /metrics/rag/prometheus` 文本格式端点。验证：tests/test_rag_observability.py 渲染扁平化与数值可解析断言

## 7. Eval Loop（PR6）

- [x] 7.1 rag_qa 数据集扩展 golden_chunks/query_variants 字段，loader 向后兼容。验证：tests/test_rag_eval_loop.py 混合数据集用例；缺 question 行报错带行号
- [x] 7.2 实现 nDCG@k 与 chunk 级 context precision/recall（runners/rag_eval.py，纯 Python；变体逐个评测取均值）。验证：tests/test_rag_eval_loop.py 数值断言；既有 test_eval_runners.py 全绿
- [x] 7.3 run_eval 门禁支持新指标名（merged_metrics 自动透传）；Makefile 新增 eval-live-gate 目标 + scripts/run_eval_live_gate.py 调用运行中 API 执行阈值判定。验证：tests/test_rag_eval_loop.py 门禁用例
- [x] 7.4 新增 `POST /chat/feedback` 与 badcase 归集（低分自动归集 + 负反馈；faithfulness 在线触发留配置开关默认关），Alembic 迁移 20260824_02 建 eval_case_candidates 表；question_hash 标点归一去重窗口。验证：tests/test_rag_eval_loop.py 归集/去重用例
- [x] 7.5 标注回流 API（GET /eval/cases、approve/reject、GET /eval/dataset 合并 JSONL 含 provenance）；/eval/runs 检索跑批合并 DB 已批准案例。验证：tests/test_rag_eval_loop.py 回流含溯源字段断言
- [x] 7.6 reindex A/B 对比 runner（eval/runners/reindex_ab.py）：同数据集双路回归 + 逐项 delta + 退化样本明细 + 报告落对象存储。验证：tests/test_rag_eval_loop.py 报告文件生成与差异断言

## 8. 收尾

- [x] 8.1 更新 docs/architecture.md §6/§7/§8（Stage 契约、诊断、观测、eval loop）与 §8.1 错误码表；新增 RAG_* 配置项写入 .env.example 与 shared/config.py 描述。验证：文档与实际配置项一一对应
- [x] 8.2 全量回归：本地 CI 三道门禁全绿——smoke_import 通过；pytest 103 passed（唯一失败 test_tool_store 为干净 HEAD 上即复现的预存问题）；mock eval 门禁含新指标 ndcg_at_k=1.0 全通过。Compose 端到端冒烟已补跑通过（scripts/smoke_compose_e2e.py 11/11：上传→四阶段血缘→检索问答引用→SSE rag.diagnostics（final 前、含三路 legs 与五阶段计时）→/metrics/rag+prometheus）。**补跑发现并修复一处缺陷**：LangGraph 在子任务中执行工具节点，ContextVar 记录的检索诊断无法跨回 SSE 生成器任务，导致 rag.diagnostics 事件与低分 badcase 归集在线上链路失效；修复为请求级 _diag_key 存取（chat.py 注入 retrieval_scope、deps.py 适配器按 key 存放，保留 ContextVar 回退路径），相关单测 16 项与全量回归均绿
