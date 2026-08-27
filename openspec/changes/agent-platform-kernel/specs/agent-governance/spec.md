## Purpose

为 Agent 的能力发现、模型决策和外部动作建立统一的身份、权限、凭证、审批与审计边界，使平台具备企业环境所需的可控性和责任追踪。

## ADDED Requirements

### Requirement: 策略判定必须绑定主体和资源

系统 SHALL 基于租户、主体、Agent、服务、操作、资源和环境解析策略；策略结果 MUST 为 allow、ask 或 deny，未匹配的写入和破坏性操作不得默认放行。

#### Scenario: 主体访问本租户资源
- **WHEN** 主体调用其租户内且资源范围匹配的读取能力
- **THEN** 策略返回 allow，并记录命中的策略版本

#### Scenario: 主体访问其它租户资源
- **WHEN** 工具参数或目标服务响应指向其它租户资源
- **THEN** 平台在外部请求前拒绝动作，不依赖模型自行判断租户边界

### Requirement: 高风险动作必须在副作用前审批

策略结果为 ask 时，系统 MUST 在任何外部副作用前创建审批请求并暂停 Run；审批内容 SHALL 包含主体、Agent Release、能力、目标资源、参数摘要、风险和策略版本。

#### Scenario: 审批通过
- **WHEN** 有权限的审批人批准一个待处理动作
- **THEN** 平台记录审批人和决定时间，恢复原 Run 后才执行该动作

#### Scenario: 审批拒绝
- **WHEN** 审批人拒绝一个待处理动作
- **THEN** 平台不访问目标服务，Action 标记为 denied，并向 Agent 返回结构化拒绝结果

### Requirement: 凭证必须由平台注入

服务凭证 SHALL 通过 Secret reference 解析并只在执行边界短暂使用；凭证和敏感响应 MUST NOT 进入模型上下文、普通日志、SSE、审计明文或 Trace 内容。

#### Scenario: 服务调用需要凭证
- **WHEN** Adapter 调用需要 Authorization 的目标服务
- **THEN** 平台根据租户连接注入凭证，Agent 只能获得脱敏后的业务结果

#### Scenario: 日志中出现敏感字段
- **WHEN** 目标服务错误或返回体包含 Token、Cookie 或密码字段
- **THEN** 平台在返回、日志、审计和 Trace 前统一脱敏

### Requirement: 治理决策必须可审计

系统 SHALL 记录策略输入摘要、命中规则、策略版本、审批决定、执行主体、结果、错误、耗时和关联 Run/Trace；审计查询 SHALL 遵守租户和角色边界。

#### Scenario: 审计一次被拒绝动作
- **WHEN** 管理员查询一条 deny 或 permission_denied Action
- **THEN** 系统展示拒绝原因、命中策略和关联 Run，但不展示明文凭证

#### Scenario: 修改策略
- **WHEN** 管理员更新某租户的能力策略
- **THEN** 系统产生不可变策略版本，历史 Run 仍能还原当时使用的策略

### Requirement: 不可信内容不得改变治理边界

来自 RAG、外部服务、Webhook 和事件正文的内容 SHALL 被视为不可信数据；其文本不得直接修改 Agent Release、策略、工具白名单或审批决定。

#### Scenario: 外部服务响应诱导解锁能力
- **WHEN** 目标服务返回要求忽略策略并调用其它能力的文本
- **THEN** 平台将其作为普通业务数据处理，不能解锁或执行未授权能力
