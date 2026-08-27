# eval-runs Specification(增量)

## Purpose

让每一次评测运行成为可追溯的质量记录:运行后可按 ID 查回指标与逐案例明细,携带触发方式与配置快照,作为基线对比、趋势分析与合规证据的共同底座。

## ADDED Requirements

### Requirement: 评测运行自动持久化

每次成功执行评测(`POST /api/v1/eval/runs`,任意 kind)系统 SHALL 创建一条持久化运行记录,包含:kind、数据集引用、触发方式(manual/ci/live_gate/scheduled)、配置快照(模型路由、fail-under 阈值、代码版本等)、聚合指标与逐案例明细。逐案例明细 SHALL 包含案例输入、输出摘要、得分与耗时。

#### Scenario: 评测后可按 ID 查回
- **WHEN** 客户端触发一次 retrieval 评测并收到响应
- **THEN** 响应含非空 `run_id`,且 `GET /eval/runs/{run_id}` 能查回相同指标与逐案例明细

#### Scenario: 配置快照随运行保存
- **WHEN** 带 `fail_under` 或指定数据集的评测完成
- **THEN** 运行记录的配置快照中可查到该数据集引用与阈值

### Requirement: 运行列表查询

系统 SHALL 提供 `GET /api/v1/eval/runs`,按开始时间倒序返回运行摘要(kind、触发方式、数据集引用、聚合指标、状态、时间),支持按 kind 过滤与 limit/offset 分页。

#### Scenario: 按 kind 过滤分页
- **WHEN** 存在 retrieval 与 trajectory 两类运行且客户端请求 `kind=retrieval&limit=10`
- **THEN** 仅返回 retrieval 运行,数量不超过 10 条

### Requirement: 运行详情查询

系统 SHALL 提供 `GET /api/v1/eval/runs/{run_id}`,返回完整记录(含逐案例明细);不存在的 run_id SHALL 返回 404。

#### Scenario: 查询不存在的运行
- **WHEN** 客户端请求不存在的 run_id
- **THEN** 返回 404 且响应体含错误说明

### Requirement: 持久化失败不阻断评测

运行记录写入失败时系统 MUST NOT 使评测请求失败;评测结果 SHALL 正常返回,仅记录持久化异常日志。

#### Scenario: 存储异常时评测仍成功
- **WHEN** 运行存储不可用且客户端触发评测
- **THEN** 评测正常返回结果,响应中 `run_id` 为 null

## ADDED Requirements(鉴权沿用)

以上端点 SHALL 与现有 `/eval/*` 端点一致,经 `require_api_key` 鉴权。
