## Purpose

统一接入 Webhook、消息和定时任务等外部触发源，将可信事件转换为受策略限制、可去重、可恢复的 Agent Run，而不是让事件直接执行工具。

## ADDED Requirements

### Requirement: 触发事件必须验证来源和租户

系统 SHALL 在解析事件前验证签名或等价来源凭证、时间窗口、服务注册状态和租户映射；验证失败 MUST 不创建 Run 或外部动作。

#### Scenario: 合法服务事件
- **WHEN** 已注册服务提交签名有效且能映射租户的事件
- **THEN** 系统接受事件并创建受限的异步 Run

#### Scenario: 非法事件
- **WHEN** 签名错误、请求过期或服务未注册
- **THEN** 系统拒绝事件，不创建 Run，并记录安全审计摘要

### Requirement: 事件接收必须幂等去重

系统 SHALL 按租户、触发源和 event_id 对事件去重；重复事件不得创建多个业务 Run 或重复执行已确认成功的动作。

#### Scenario: 重复投递
- **WHEN** 相同事件在接收前后被投递多次
- **THEN** 系统只保留一个事件处理记录，并返回已有 run_id 或 duplicate 状态

### Requirement: 触发执行必须异步化

事件接口 SHALL 在完成验证、持久化和排队后快速返回；长时间的模型调用、审批和服务动作 MUST 在后台执行，并能查询 Run 状态。

#### Scenario: 长任务触发
- **WHEN** 事件会触发多步 Agent 流程
- **THEN** 接口返回 queued/run_id，不等待流程完成，后台消费者负责推进状态

### Requirement: 触发器必须限制执行范围

每个 Trigger SHALL 声明 Agent Release、Capability 白名单、资源范围、最大步骤、最大耗时和最大成本；事件正文不得修改这些限制。

#### Scenario: 事件尝试扩大能力范围
- **WHEN** 事件内容要求调用未列入订阅白名单的写能力
- **THEN** Agent 不能发现可执行 Schema 或执行该能力，并记录 capability_not_authorized

#### Scenario: 触发预算耗尽
- **WHEN** 运行达到触发器预算
- **THEN** 系统停止创建新的 Action，记录 budget_exceeded，并将 Run 置为可审查状态
