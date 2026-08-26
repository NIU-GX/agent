# 设计:add-eval-regression-gate

## Context

change-1 已落库 eval_runs(含逐案例明细)。门禁现状:`run_eval_live_gate.py` 单点阈值。LLM 输出天然波动 → 需要容差化的相对比较而非精确相等。

## Goals / Non-Goals

**Goals:** 基线管理、统计容差化对比、live gate 集成、CI 可选 job。
**Non-Goals:** 自动回滚、A/B 流量实验、mock(CI)模式引入基线(见 proposal)、复杂显著性检验(配对 t 检验等——案例量上来后再评估)。

## Decisions

- **D1 基线存储**:eval_runs 加 `is_baseline` 布尔列(kind 内唯一由应用层保证:设新基线时先清同 kind 旧标记,单条 UPDATE 事务)。备选(单独 baseline 表)被拒——查询场景总是"某 kind 的当前基线 run",列 + 过滤最直接。
- **D2 对比算法**(纯函数,置于 eval 包 `comparison.py`,API/脚本共用):
  - 按 question 文本配对两轮 details;
  - 聚合差值 = target - base;方向表:`avg_steps` 低优,其余数值高优;
  - 回归 = 任一指标不利变化 > 容差(默认 0.02,可传参);
  - 劣化案例 = passed True→False 或 score 下降超容差的配对。
  备选(要求统计显著性)被拒:v1 数据规模不足,先以容差防噪声误伤。
- **D3 不可比校验**:kind 与 dataset_ref(entity:{id} 或文件名)都相同才可比,否则 HTTP 409 / ValueError。
- **D4 live gate 演进**:脚本加 `--baseline auto|<run_id>|off`(默认 off 保持兼容);auto=评测后查 GET /eval/runs?kind=&limit=1 取 is_baseline… 不对,需要专门入口——直接调 compare API 前,用新增 `GET /eval/runs/baseline?kind=` 取当前基线。脚本退出码:阈值失败或回归均非 0。
- **D5 CI job**:独立 job `eval-live-gate`,`if: vars.EVAL_BASE_URL != ''` 门控;secrets 缺失即跳过,不挡主干流水线。

## Risks / Trade-offs

- [question 配对在回流案例改写后失配] → 失配计入 unpaired,不计入劣化,报告可见
- [多指标同时轻微劣化叠加] → v1 按单指标判定;后续可加"≥k 个指标劣化"复合规则
- [基线长期不更新导致标准僵化] → 概览页展示基线时间;运营流程(人工)定期刷新

## Migration Plan

迁移 `20260826_03_eval_run_baseline.py`:eval_runs 加 `is_baseline` 列(server_default false)+ 索引 (kind, is_baseline)。

## Open Questions

（无)
