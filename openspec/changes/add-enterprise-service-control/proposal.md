## Why

当前 Agent 能够检索知识、选择工具并执行 Webhook，但还不能以企业服务的业务语义安全地完成查询、变更和结果确认。将任意 HTTP 调用暴露给模型会带来权限越界、重复写入、凭证泄露和失败后状态不确定等问题；现在需要把现有 ToolRegistry、HITL、运行追踪和幂等能力收敛成一套可接入真实 B 端服务的受控执行链路。

## What Changes

- 新增企业服务连接器模型：服务连接配置、租户身份映射、类型化业务工具、输入输出 Schema 和服务健康状态。
- 新增一个示例 B 端服务适配器及沙箱/Mock 适配器，优先覆盖查询、读取和少量明确的写操作。
- 新增服务动作策略：按租户、主体、服务、操作和资源判定 allow/ask/deny，并支持高风险动作人工审批。
- 新增受控动作执行：dry-run、幂等键、超时分类、有限重试、写后状态验证和统一错误码。
- 新增服务动作审计：记录调用主体、策略版本、审批结果、输入摘要、响应状态、耗时和最终状态；敏感凭证不得进入 Agent transcript。
- 新增面向服务事件的 Agent Run 触发入口，支持签名校验、事件去重和异步执行；保留现有人工对话入口。
- 扩展前端/管理 API，展示服务连接、工具风险、审批状态和动作审计摘要；现有对话 SSE 事件保持向后兼容，新增事件只做增量扩展。

## Capabilities

### New Capabilities

- `service-integrations`: 企业服务连接、租户身份、类型化业务工具注册和健康检查。
- `controlled-service-actions`: 服务操作的风险策略、人工审批、幂等执行、验证、错误处理和审计。
- `service-events`: 企业服务事件接入、签名验证、去重和异步 Agent Run 触发。

### Modified Capabilities

- `admin/pages`: 能力管理页增加服务连接、动作风险和审计摘要的管理与查看要求。

## Impact

- 影响 `backend/packages/agent-core` 的工具执行与权限边界、`backend/packages/shared` 的连接/动作/审计存储、`backend/apps/api` 的管理 API、事件入口和现有聊天装配层。
- 需要新增数据库迁移，并可能新增 `backend/packages/integrations` 包；服务端凭证通过 Secret reference 或环境配置注入，不进入数据库明文、Prompt 或 Langfuse 内容。
- 可能复用现有 RabbitMQ、Postgres、Langfuse 和 ToolRegistry；不要求新增消息中间件。
- 现有 `POST /api/v1/chat/stream`、`POST /api/v1/chat/resume` 和 SSE 事件保持兼容；新增服务动作事件使用独立的、可忽略的事件类型。
- 首期以一个服务和沙箱环境为验收范围，不承诺接入任意第三方 API，也不承诺跨服务分布式事务。

## Non-goals

- 不允许模型自由拼接 URL、Header、SQL 或任意脚本来控制企业服务。
- 不实现跨多个企业服务的原子分布式事务；需要跨服务时只提供 Saga/补偿设计的扩展点。
- 不在首期实现完整 OAuth/SSO 产品，只抽象凭证引用和租户身份映射接口。
- 不将所有现有 Webhook 一次性迁移；保留兼容路径，但新服务接入必须使用类型化连接器。
- 不新增更多 Agent 策略，不以 Multi-Agent 数量作为本变更目标。
