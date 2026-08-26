## Purpose

定义子代理派生能力：在任意策略下以元工具方式派生隔离上下文的嵌套运行时，替代原 Multi-Agent 固定 fan-out 图，并约束其隔离性与递归边界。

## ADDED Requirements

### Requirement: spawn_subagent 元工具
运行时 SHALL 注册 `spawn_subagent` 元工具（默认对模型可见），入参含目标（goal）与可选工具白名单（tools）；调用时 MUST 派生嵌套主循环：独立 thread、独立 trace span、独立 transcript，其初始上下文仅含 goal 与受限工具目录，不含父会话消息。

#### Scenario: 派生隔离子代理
- **WHEN** 模型调用 spawn_subagent(goal="检索A库并总结", tools=["knowledge_search"])
- **THEN** 子代理以独立 thread 运行，其 transcript 不含父会话任何消息，可用工具仅为白名单与 unlocked 的交集

### Requirement: 工具集受限
子代理可用工具 SHALL 为入参白名单与父级已解锁工具的交集；元工具（含 spawn_subagent 自身）MUST NOT 注入子代理工具目录，实现深度 1 的硬限制。子代理超时 `subagent_timeout_sec` 后 MUST 以失败结果返回父循环，不得悬挂。

#### Scenario: 禁止递归派生
- **WHEN** 子代理模型在响应中尝试调用 spawn_subagent
- **THEN** 该调用不真实执行，回灌 `subagent_depth` 错误结果供模型改道

#### Scenario: 子代理超时
- **WHEN** 子代理运行超过 subagent_timeout_sec
- **THEN** 父循环收到 ok:false 超时结果并继续，父 run 不失败

### Requirement: 结果合并
子代理终结时 SHALL 将其最终答案与引用返回父循环：答案作为工具结果消息回灌父 transcript，引用 MUST 合并进父 run 的 citations（去重），子代理的步数与 token 用量计入父 run 的运行登记。

#### Scenario: 引用透传
- **WHEN** 子代理产出 2 条引用的答案
- **THEN** 父 run 最终 citations 含该 2 条（与父自身引用去重合并），SSE citation 事件可含子代理来源
