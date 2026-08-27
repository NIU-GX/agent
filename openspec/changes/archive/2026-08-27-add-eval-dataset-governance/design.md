# 设计:add-eval-dataset-governance

## Context

数据集现为包内 JSONL(rag_qa.jsonl / agent_tasks.jsonl)+ `EvalCaseStore.approved_dataset_rows()` 运行期合并。golden_doc_ids 是占位 ID,heading 锚点(golden_chunks)是 live 兼容的真实定位手段。

## Goals / Non-Goals

**Goals:** 实体化 + 种子导入 + 回流并入 + 锚点解析 + runs 按 entity 评测。
**Non-Goals:** Web 编辑器、PII 清洗、血缘追踪、指标变更(见 proposal)。

## Decisions

- **D1 轻量版本化**:cases 行带整数 `version`,`datasets.latest_version` 指针;任一历史版本可按 version 过滤重现,不建快照副本表。备选(每版本全量复制)被拒——数据量小,收益不抵复杂度。
- **D2 导入幂等键**:实体按 name 唯一;重复导入直接返回既有实体(不做 diff 合并,v1 保持简单)。案例级防重用 question 归一化哈希(复用 `eval_case_store.question_hash`)。
- **D3 锚点解析 = 检索探针**:对每个待解析案例以其问题调用容器检索(top-k),取命中 metadata.heading_path 与 golden_chunks 的交集,交集所属 doc_id 集合大小恰为 1 时回填。理由:无需新索引查询能力、租户/kb 权限天然复用;局限(漏召回则解析不到)可接受——解析是辅助回填而非 ground truth 来源,失败留人工。逐条顺序执行限速,kb_ids 参数透传检索范围。
- **D4 runs 引用方式**:`EvalRunRequest` 增加可选 `dataset_id`;给出时行来源=DB 实体全部启用案例(行字段与 JSONL schema 一致,runner 无感知);run 记录 `dataset_ref=entity:{id}`。
- **D5 回流并入去重**:sync 时对 approved 案例按 candidate_id 记录 `external_key`,已存在即跳过。

## Risks / Trade-offs

- [解析探针漏召回→解析率低] → 统计口径暴露 resolved_count,缺口走人工审核
- [导入大文件阻塞事件循环] → v1 数据集规模(百级行)JSONL 同步解析可接受;后续量大再改后台任务
- [双源(文件/DB)长期并存] → runs 已支持双引用;回归门禁落地后回归集统一走 DB 实体

## Migration Plan

迁移 `20260826_02_eval_datasets.py`(revises `20260826_01`):建 `eval_datasets` / `eval_dataset_cases`;downgrade drop。

## Open Questions

（无)
