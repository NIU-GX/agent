# 提案:基线对比与回归门禁(阶段1)

## Why

现有 `--fail-under` 单点阈值门禁只能判断"绝对分数是否达标",无法发现"比上次绿了的时候变差"的回归;且 LLM 输出存在天然波动,小数据集上单次比较会被噪声误伤。企业级发布流程需要:有基线、懂统计的门禁。

## What Changes

- 基线管理:标记某次持久化 run 为基线(手动指定或默认取最近一次通过门禁的 run)。
- 对比 API:`GET /api/v1/eval/runs/compare?base={run_id}&target={run_id}`,输出逐案例配对差异与聚合指标差值。
- 回归判定规则:同数据集同 kind 才可比;指标下降超过容差且配对案例劣化数显著(非随机波动)才判回归,避免单案例抖动拦截发布。
- 门禁增强:`scripts/run_eval_live_gate.py` 支持 `--baseline <run_id>` 模式,先取基线再对比,回归时退出码非 0 并输出劣化案例清单。
- CI 接线:GitHub Actions 增加 pre-deploy live gate job(调用运行中环境的 `/eval/runs` + 基线对比),PR 评论输出评测报告摘要。

## Capabilities

### New Capabilities
- `eval-regression-gate`: 以持久化 run 为基线的回归检测与发布门禁——可比性前提、统计容差规则、对比输出契约、CI/live gate 集成行为。

### Modified Capabilities

（无 —— 复用 eval-runs 的存储与查询能力,不改变其需求）

## Non-goals

- 不做多臂 A/B 实验平台与流量分配(仅离线/门禁场景对比)
- 不做自动回滚(门禁只阻断,处置由人决策)
- 不做前端对比视图(后续 UI 变更)
- mock(CI)模式不引入基线逻辑——mock 是确定性冒烟,单点阈值足够

## Impact

- **API**:新增 1 个对比端点 + 基线标记接口;均不改动既有端点行为。不涉及 SSE。
- **DB**:`eval_runs` 表新增 baseline 标记字段(Alembic 迁移),依赖 add-eval-run-persistence 先落地。
- **代码**:`scripts/run_eval_live_gate.py`(基线模式)、`.github/workflows/ci.yml`(新 job)、`apps/api/eval_api.py`(对比端点)。
- **依赖**:无新增。
