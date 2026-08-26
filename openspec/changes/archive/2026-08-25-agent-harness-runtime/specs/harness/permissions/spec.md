## Purpose

定义工具权限模式引擎：在 ToolRegistry 既有门禁（解锁/Schema/幂等）之外提供外层 allow/ask/deny 控制，ask 复用既有 HITL 中断与恢复通道，形成双层防线。

## ADDED Requirements

### Requirement: 三态权限模式
每个工具 SHALL 具有权限模式 `allow`（默认，直接执行）/ `ask`（执行前中断等待人工确认）/ `deny`（拒绝执行）；模式来源为 settings 默认映射 + 管理端动态覆盖，动态覆盖 MUST 即时生效于后续调用。权限判定 MUST 先于工具真实执行。

#### Scenario: deny 拒绝并回灌
- **WHEN** 工具 X 配置为 deny 且模型调用 X
- **THEN** X 不真实执行，回灌 `ok:false, error_code:"permission_denied"` 结果消息，循环继续，模型可改道其他工具

#### Scenario: allow 默认直通
- **WHEN** 工具 Y 无任何权限配置且模型调用 Y
- **THEN** 判定为 allow，进入 ToolRegistry 既有门禁与执行路径，行为与改造前一致

### Requirement: ask 中断复用 HITL 通道
`ask` 模式工具被调用时 SHALL 以 interrupt 中断运行并产出 `hitl_required` SSE 事件（kind=tool_permission，含工具名与调用参数），经 `/chat/resume` 恢复：批准则执行该调用后继续循环，拒绝则回灌 permission_denied 结果继续循环。中断与恢复语义 MUST 与既有 HITL（计划审批）共用同一通道且互不干扰。

#### Scenario: ask 批准后执行
- **WHEN** webhook 写类工具为 ask、模型调用它、用户经 resume 批准
- **THEN** 恢复后该工具真实执行，结果回灌，循环继续

#### Scenario: ask 拒绝后改道
- **WHEN** 同上前置但用户拒绝
- **THEN** 该调用不执行，回灌 permission_denied，模型收到错误结果可改道

### Requirement: 与 ToolRegistry 门禁的层次关系
权限引擎为外层判定，ToolRegistry 既有解锁（渐进披露）、JSON Schema 校验、幂等缓存 SHALL 保持原语义在内层执行；权限 allow 不绕过内层任何检查。

#### Scenario: allow 但未解锁
- **WHEN** 工具 Z 权限为 allow 但不在当前 unlocked_tools 中
- **THEN** Z 不出现在送入模型的工具目录中，模型无法调用（渐进披露语义不变）
