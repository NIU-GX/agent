# 提案：评测运行持久化（阶段0 · 地基）

## Why

当前 `POST /api/v1/eval/runs` 同步返回结果后即丢弃，没有 eval_run 持久化：无法回答"这次比上次好了还是差了"、无法追溯某次门禁通过时的代码与配置快照。这是发布门禁（基线对比）、在线质量运营（趋势）与合规报告（证据链）三个方向的共同前置，因此最先落地。

## What Changes

- 新增 `eval_runs` 与 `eval_run_details` 两张表（SQLAlchemy，复用 shared/db Base 模式）：run 级存 kind、数据集版本引用、触发方式（manual/ci/scheduled/live_gate）、配置快照（git sha、prompt 版本、模型路由、fail-under 阈值）、聚合指标；明细级存逐案例输入输出、得分、延迟、token 用量。
- 新增 `EvalRunStore`（`shared/` 包，模式对齐 `EvalCaseStore`），写入路径接入三种 runner 的返回点。
- 新增只读 API：
  - `GET /api/v1/eval/runs`：分页列表（按 kind/时间过滤）
  - `GET /api/v1/eval/runs/{run_id}`：详情含逐案例明细
- `POST /api/v1/eval/runs` 响应中追加 `run_id` 字段。

## Capabilities

### New Capabilities
- `eval-runs`: 评测运行的持久化存储、配置快照与查询 API。定义 run/detail 数据完整性要求、查询过滤行为、以及触发方式标注规范。

### Modified Capabilities

（无 —— 现有 admin/chat 等 spec 的需求不变；`POST /eval/runs` 仅追加响应字段，见 Impact）

## Non-goals

- 不做跨 run 对比与回归判定（属 `add-eval-regression-gate`）
- 不做数据集版本管理实体（属 `add-eval-dataset-governance`），本期 run 记录数据集文件名+行数指纹
- 不做前端仪表盘（后续独立变更）
- 不改变评测指标计算逻辑本身

## Impact

- **API**：`POST /api/v1/eval/runs` 响应新增 `run_id`（向后兼容，纯增量）；新增两个只读 GET 端点。不涉及 SSE 契约。
- **DB**：两张新表，需 Alembic 迁移；仅新增不改既有表。
- **代码**：`backend/apps/api/app/api/v1/eval_api.py`（写入点）、`backend/packages/shared/`（新 store）、`migrations/`。
- **依赖**：无新增外部依赖。
