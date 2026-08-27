## Purpose

统一描述和调度内置工具、企业服务适配器、MCP、Skill、RAG 及人工审批能力，让 Agent 面向稳定的业务契约，而不是面向某一种协议或基础设施。

## ADDED Requirements

### Requirement: 所有能力必须使用统一契约

每个 Capability SHALL 具有稳定标识、版本、描述、输入 Schema、输出 Schema、风险级别、所需权限、资源范围、是否有副作用、验证方式和 Transport 信息。

#### Scenario: 注册一个类型化能力
- **WHEN** 平台注册一个包含完整契约的能力
- **THEN** Agent 可以发现该能力，并且调用参数和返回值遵循声明的 Schema

#### Scenario: 能力契约缺少风险信息
- **WHEN** 注册的写操作没有风险级别或权限范围
- **THEN** 平台拒绝注册，不能通过默认策略把该能力暴露给 Agent

### Requirement: 能力发现必须与执行授权分离

系统 SHALL 允许能力出现在目录中但未被当前 Agent/主体授权；只有同时满足 Agent Release、主体策略、资源范围和运行时解锁条件的能力才能进入可执行集合。

#### Scenario: 可发现但未授权的写能力
- **WHEN** Agent 能看到某个写能力的名称和描述但当前主体没有权限
- **THEN** 完整调用 Schema 或执行入口不可用，直接调用返回 capability_not_authorized

#### Scenario: Skill 激活尝试越权解锁
- **WHEN** Skill 声明解锁一个不在 Agent Release 白名单中的能力
- **THEN** 平台保留目录信息但拒绝执行解锁，不能扩大运行时授权集合

### Requirement: 能力必须隐藏底层传输和凭证

Agent 调用 Capability 时 MUST 使用业务参数；平台不得要求模型传入 URL、HTTP Header、Token、连接 ID 或其它底层凭证信息。Transport 可以是 HTTP、SDK、gRPC、MCP 或消息队列，但不得改变上层契约。

#### Scenario: HTTP Adapter 执行业务能力
- **WHEN** Agent 调用 ticket.get 并提供 ticket_id
- **THEN** Adapter 在服务端选择租户连接并发起请求，模型无需知道 URL 或 Authorization

#### Scenario: MCP Transport 执行能力
- **WHEN** Capability 通过 MCP Server 提供
- **THEN** MCP 调用仍经过平台的授权、预算、审计和结果脱敏边界，不可绕过治理层

### Requirement: 能力版本和健康状态必须可见

系统 SHALL 记录能力版本、来源、健康状态、最近错误和兼容性状态；禁用或不健康的能力不得被新的 Run 选择，已有 Action 必须保留原版本信息。

#### Scenario: 能力版本升级
- **WHEN** 管理员发布同一能力的新版本
- **THEN** 新 Run 使用新版本，运行中的 Run 继续使用其快照版本

#### Scenario: 能力健康检查失败
- **WHEN** 能力的 Transport 或目标服务不可用
- **THEN** 能力被标记为 degraded/unavailable，并返回分类错误，不影响其它能力执行

### Requirement: 平台必须支持可替换的能力提供者

同一个能力契约 SHALL 可以由内置实现、Service Adapter 或 MCP Provider 提供；替换 Provider 不得要求 Agent Prompt 依赖具体 SDK、URL 或协议细节。

#### Scenario: 用 Fake Provider 替换真实服务
- **WHEN** 测试环境将真实服务 Provider 替换成 Fake Provider
- **THEN** 相同 Agent Run 和能力契约可以完成确定性测试
