## ADDED Requirements

### Requirement: 管理员可以管理企业服务连接

管理台 SHALL 展示服务名称、租户、连接状态、健康检查时间和错误摘要；连接凭证 SHALL 只显示脱敏信息或 Secret reference，不显示明文。

#### Scenario: 查看服务连接列表
- **WHEN** 管理员打开服务连接页
- **THEN** 系统展示其有权租户的连接和当前健康状态，不展示其它租户连接

### Requirement: 管理员可以查看和管理动作策略

管理台 SHALL 展示服务工具的风险级别、所需权限、allow/ask/deny 策略和当前版本；修改策略 SHALL 产生版本记录并影响后续运行。

#### Scenario: 将写操作设为人工审批
- **WHEN** 管理员把某个服务写操作策略更新为 ask
- **THEN** 后续 Agent 运行在该操作真正执行前进入审批状态，并显示新的策略版本

### Requirement: 管理员可以查看动作审计

管理台 SHALL 支持按租户、服务、run、主体和状态过滤动作记录，并展示计划、审批、执行、验证和失败原因摘要。

#### Scenario: 查看失败动作
- **WHEN** 管理员筛选 verification_failed 或 unknown 动作
- **THEN** 系统展示可关联的 Trace、幂等键和建议的恢复动作，不展示敏感凭证
