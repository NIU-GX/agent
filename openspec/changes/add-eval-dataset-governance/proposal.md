# 提案：评测数据集治理(阶段0 · 地基)

## Why

当前离线数据集是仓库内两个 JSONL 文件(rag_qa.jsonl 已扩充至 21 行、agent_tasks.jsonl 12 行),但存在结构性缺陷:golden_doc_ids 使用占位 ID(doc_react 等),而真实上传文档的 doc_id 是系统 UUID(`documents.py:104`),live 评测永远无法命中;数据集无版本、无场景标签,回归集与探索集混在一起;"锚点→真实 doc_id"的解析只能靠人工。

## What Changes

- 新增 `eval_datasets` / `eval_dataset_cases` 表:数据集实体化,支持版本快照、标签(regression / security / kb:<id>)、启用状态。
- 种子导入:仓库 JSONL 作为各数据集 v1 导入,后续审批回流直接写入 DB 版本(替代当前"文件+DB 合并读取"的临时方案)。
- 锚点解析任务:给定知识库,将 golden_chunks 的 heading_path 锚点批量解析为实际 doc_id/chunk_id 并回填,消除 live 评测的假 ID 问题。
- API:
  - `GET /api/v1/eval/datasets`:列表(含版本与标签)
  - `POST /api/v1/eval/datasets/{id}/resolve`:触发锚点解析
  - `/eval/runs` 请求体支持指定 dataset_id(DB 实体)或沿用文件名(兼容)

## Capabilities

### New Capabilities
- `eval-datasets`: 评测数据集的实体化管理——版本化、标签、种子导入、审批回流落库、锚点到真实文档 ID 的解析。

### Modified Capabilities

（无）

## Non-goals

- 不做数据集 Web 编辑器(前端后续变更)
- 不做 PII 清洗自动化(列入安全套件的关联任务)
- 不改变检索/生成/轨迹指标的实现
- 本期不做数据集间血缘追踪

## Impact

- **API**:新增 2 个端点;`POST /eval/runs` 请求体新增可选 `dataset_id` 字段(向后兼容)。不涉及 SSE。
- **DB**:两张新表 + Alembic 迁移;`EvalCaseStore.approved_dataset_rows` 的合并逻辑迁移为写路径,原方法保留至回归门禁切换完成。
- **代码**:`shared/`(新 store)、`apps/api/eval_api.py`(数据集来源切换)、`rag/retrieve/service.py`(为锚点解析提供 heading_path 查询)、`scripts/seed_docs/`(扩充后的语料作为导入源)。
- **已知配套修复**(已在本提案前完成):mock 工厂支持 query_variants 与 chunk 锚点(`scripts/run_eval.py`)、runner 空 chunk_id 过滤(`rag_eval.py`)。
