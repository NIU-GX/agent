## ADDED Requirements

### Requirement: 管理台提供平台资源总览

管理台 SHALL 将 Agent、Capability、Policy、Release、Run 和 Audit 作为可关联的平台资源展示，并在详情中提供租户、版本和状态信息。

#### Scenario: 查看一个 Agent Release
- **WHEN** 管理员打开 Agent Release 详情
- **THEN** 系统展示其模型、Prompt、Capability、Policy、触发器、预算和评测门禁引用

### Requirement: 管理台提供能力与策略治理

管理台 SHALL 支持查看能力来源、Transport、版本、风险级别、健康状态和授权范围，并支持按租户维护策略；敏感凭证 SHALL 只显示脱敏信息或 Secret reference。

#### Scenario: 查看 MCP 和 HTTP 能力
- **WHEN** 管理员查看两个使用不同 Transport 的能力
- **THEN** 界面以统一能力契约展示它们，并额外标明 Transport，不要求使用者理解底层调用细节

#### Scenario: 修改能力策略
- **WHEN** 管理员将一个写能力从 allow 改为 ask
- **THEN** 系统产生新的策略版本，并显示后续 Run 将需要审批

### Requirement: 管理台提供 Run、Action 和审计追踪

管理台 SHALL 支持按租户、Agent、Release、主体、Capability、状态和时间查询 Run/Action，并展示每个动作的策略、审批、执行、验证和 Trace 关联。

#### Scenario: 定位一次失败动作
- **WHEN** 管理员按 `unknown` 或 `verification_failed` 筛选动作
- **THEN** 系统展示幂等键、目标资源、失败原因、恢复建议和关联 Trace，不展示明文凭证

### Requirement: 管理台提供 Release 发布控制

管理台 SHALL 展示 Release 的评测门禁结果、灰度范围、当前状态和可回滚版本；未通过门禁的 Release 不得提供激活操作。

#### Scenario: 质量门禁未通过
- **WHEN** candidate Release 的关键指标低于阈值
- **THEN** 激活按钮不可用，并可查看退化案例和 baseline 对比

#### Scenario: 回滚健康版本
- **WHEN** 管理员选择历史健康 Release 回滚
- **THEN** 新 Run 使用目标版本，历史 Run 的 Release 绑定不发生变化
