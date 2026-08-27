## Purpose

把 Agent 的模型、Prompt、能力、策略、知识范围、触发器和预算组合成可评测、可发布、可灰度、可回滚的不可变版本，形成平台级运行生命周期。

## ADDED Requirements

### Requirement: Agent 必须通过不可变 Release 运行

每个运行中的 Agent SHALL 绑定一个不可变 Release；Release SHALL 包含模型配置、Prompt 版本、Capability 白名单、Policy 版本、知识范围、Trigger 配置和预算。

#### Scenario: 创建 Agent Release
- **WHEN** 管理员提交一组合法的 Agent 配置
- **THEN** 系统创建不可变 Release，并为每个配置项保留版本引用或快照

#### Scenario: 修改已运行版本
- **WHEN** 管理员修改已被 Run 使用的 Prompt 或 Capability 配置
- **THEN** 系统创建新版本，不改变已有 Run 的行为和可追溯性

### Requirement: Release 激活前必须通过质量门禁

系统 SHALL 支持为 Release 绑定评测集和最低阈值；未通过检索、回答、轨迹、安全、成本或延迟门禁的 Release MUST 不能激活到生产流量。

#### Scenario: 新版本评测退化
- **WHEN** candidate Release 相比 baseline 在关键指标上超过允许退化阈值
- **THEN** 系统拒绝激活并保留逐案例退化证据

#### Scenario: 新版本通过门禁
- **WHEN** Release 完成所需评测且指标满足阈值
- **THEN** 系统允许进入 staged 或 active 状态，并保存门禁运行 ID

### Requirement: Release 必须支持灰度和回滚

系统 SHALL 支持将 Release 投放到受限主体、租户或流量比例；发现运行失败率、越权率、成本或延迟异常时，管理员 SHALL 能恢复到最近的健康 Release。

#### Scenario: 灰度运行
- **WHEN** Release 被配置为只面向指定租户灰度
- **THEN** 只有匹配的 Run 使用该版本，其它 Run 继续使用当前 active Release

#### Scenario: 回滚
- **WHEN** 管理员回滚到历史健康 Release
- **THEN** 新 Run 使用回滚版本，已有 Run 继续保留原 Release 快照

### Requirement: Release 必须支持运行回放

系统 SHALL 能基于脱敏的输入、Release 快照、能力调用结果和策略决策回放一次历史 Run；回放默认不得产生真实外部副作用。

#### Scenario: 无副作用回放
- **WHEN** 管理员请求回放一条历史 Run
- **THEN** 平台使用录制的能力结果或 Fake Provider 重演流程，并明确标记 replay，不调用真实写接口

#### Scenario: 回放发现质量问题
- **WHEN** 回放结果被标记为 badcase
- **THEN** 系统可以将其关联到评测案例，并保留原 Run/Trace provenance
