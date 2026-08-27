## Purpose

为所有 Agent 任务提供统一、可暂停、可恢复、可审计的执行语义，使同步对话、异步流程和外部服务动作都遵循相同的运行状态与可靠性边界。

## ADDED Requirements

### Requirement: Agent Run 必须具有持久化生命周期

系统 SHALL 为每次 Agent 执行创建唯一 Run，并维护 queued、running、waiting_approval、succeeded、failed、cancelled 和 expired 状态；每个 Run SHALL 关联租户、主体、Agent Release、触发来源和 Trace。

#### Scenario: 创建一个人工对话 Run
- **WHEN** 主体提交一条合法对话请求
- **THEN** 系统创建带租户、主体和 Agent Release 快照的 Run，并返回可关联的 run_id

#### Scenario: 查询不存在或无权 Run
- **WHEN** 主体查询不存在的 Run 或其它租户的 Run
- **THEN** 系统返回 not found 或拒绝访问，不泄露其它租户的运行信息

### Requirement: Run 必须以 Step 和 Action 表达过程

系统 SHALL 将模型决策、能力调用、审批和验证记录为有序 Step/Action；Action SHALL 至少包含输入摘要、状态、错误分类、耗时、成本、幂等键和结果摘要。

#### Scenario: Agent 调用一个外部能力
- **WHEN** Agent 选择一个已授权 Capability
- **THEN** 系统在执行外部调用前创建 Action 记录，并将执行结果关联到对应 Step 和 Run

#### Scenario: Agent 只生成最终回答
- **WHEN** Agent 不需要调用外部能力即可完成任务
- **THEN** 系统仍创建完整 Run，但不虚构 Action 记录

### Requirement: Run 必须支持安全恢复

系统 SHALL 持久化足以恢复执行的 checkpoint、当前 Step、待处理 Action 和运行预算；进程、消费者或连接短暂失败后，恢复不得重复确认成功的副作用。

#### Scenario: 进程在两个动作之间重启
- **WHEN** Run 已完成前一个 Action 但尚未开始下一个 Action 时进程重启
- **THEN** 系统恢复 Run，从下一个未完成 Step 继续，并保留前一个 Action 的成功状态

#### Scenario: 恢复一个等待审批的 Run
- **WHEN** 主体提交合法审批决定
- **THEN** 系统恢复原 Run 的 checkpoint，而不是创建无法关联的新任务上下文

### Requirement: Run 必须执行预算和取消边界

系统 SHALL 支持最大步骤数、最大运行时长和最大成本预算；达到任一预算时 MUST 停止新的外部动作并记录可解释的终止原因。

#### Scenario: 超过成本预算
- **WHEN** 累计模型和工具成本达到 Run 预算
- **THEN** 系统不再发起新的模型或外部服务调用，并将 Run 标记为 failed，错误码为 budget_exceeded

#### Scenario: 主体取消长任务
- **WHEN** 有权限的主体取消正在运行的 Run
- **THEN** 系统阻止尚未开始的动作，正在执行的动作进入可观测的 cancelling/unknown 处理，不声称外部动作已回滚

### Requirement: 同步和异步入口必须共享执行语义

人工对话、事件触发和后台任务 SHALL 使用同一 Run/Step/Action 状态模型；现有对话 SSE MUST 保持兼容，旧客户端可以忽略新增平台事件。

#### Scenario: 事件触发的长任务
- **WHEN** 外部事件创建一个需要较长时间的 Agent Run
- **THEN** 事件入口快速返回 run_id，后台执行状态可通过 Run 查询，且动作结果仍能关联 Trace

#### Scenario: 旧前端消费新增事件
- **WHEN** 旧客户端收到未知的执行内核事件
- **THEN** 客户端仍可处理已有 token/final/error 或对应的当前 SSE 事件，不因未知事件中断连接
