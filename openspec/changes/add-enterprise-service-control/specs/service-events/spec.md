## Purpose

让企业服务的业务事件能够安全、去重并异步触发 Agent 运行，使平台从被动对话扩展到可控的企业流程自动化。

## ADDED Requirements

### Requirement: 外部事件必须经过来源校验

系统 SHALL 为事件入口配置服务级签名或等价来源校验，并在解析事件前验证签名、时间窗口和租户映射；校验失败的事件 MUST 不得创建 Agent Run。

#### Scenario: 合法签名事件
- **WHEN** 已注册服务发送签名有效、时间有效且能映射到租户的事件
- **THEN** 系统接受事件并生成异步 Agent Run

#### Scenario: 非法或过期事件
- **WHEN** 事件签名错误、时间戳过期或服务未注册
- **THEN** 系统拒绝事件，不启动 Agent，不执行任何服务动作，并记录安全审计摘要

### Requirement: 外部事件必须去重

系统 SHALL 使用服务名、租户和事件 ID 对事件去重；同一事件重复投递 MUST 最多创建一个业务 Agent Run，并返回已有运行标识或已处理状态。

#### Scenario: 消息重复投递
- **WHEN** 相同事件 ID 在消费完成前后被投递多次
- **THEN** 系统只创建一个主运行，并将后续投递标记为 duplicate

### Requirement: 事件触发必须异步执行

事件接收接口 SHALL 在完成来源校验和持久化后快速返回接收结果，Agent 执行不得阻塞事件 HTTP 请求；运行状态 SHALL 支持 queued、running、waiting_approval、succeeded 和 failed 等终态或中间态。

#### Scenario: 长时间服务动作
- **WHEN** 事件触发的 Agent 需要多步查询、审批或写入
- **THEN** 事件接口先返回 queued，后台运行通过已有运行状态和 Trace 查询

#### Scenario: 进程在执行中重启
- **WHEN** Agent 在动作之间发生进程重启或消费者重新投递
- **THEN** 系统从持久化 checkpoint 或动作状态恢复，不重复执行已确认成功的副作用

### Requirement: 事件触发必须受策略限制

系统 SHALL 为每个事件订阅声明允许的 Agent、工具、资源范围和最大预算；事件内容本身 MUST NOT 修改这些策略或解锁未授权工具。

#### Scenario: 事件只允许低风险动作
- **WHEN** 事件订阅只允许查询和评论工具
- **THEN** Agent 即使从事件内容推断出其它操作，也不能调用未授权的写工具

#### Scenario: 事件触发超过预算
- **WHEN** Agent 达到步骤、时间或成本预算
- **THEN** 系统停止后续动作，记录 budget_exceeded，并将运行标记为可审查的失败状态
