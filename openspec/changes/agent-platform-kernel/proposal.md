## Why

当前项目已经包含 RAG、Agent、MCP、Skill、Voice、评测和部署等模块，但平台边界仍围绕具体功能展开，缺少可被不同业务 Agent 复用的执行、能力、治理和发布原语。现在需要把它演化成企业级 Agent 基座：LLM 只负责在约束内做决策，平台负责身份、能力调用、动作可靠性、策略控制、恢复、审计和版本发布。

## What Changes

- 新增统一 Agent Execution Kernel，抽象 Run、Step、Action、Checkpoint、Approval 和状态转移，支持同步对话与异步长任务。
- 新增 Capability Broker，统一管理内置 Tool、企业服务 Adapter、MCP、Skill、RAG 和人工审批能力；发现、授权和执行分层。
- 新增 Governance 层，统一租户/主体身份、资源范围、Secret reference、风险策略、审批和审计。
- 新增 Agent Definition 与 Release 生命周期，将模型、Prompt、Capability、Policy、触发器、预算和评测集绑定为不可变版本，支持回归门禁和回滚。
- 新增 Trigger Runtime，接收 Webhook、消息和定时事件，安全去重后创建受限的异步 Agent Run。
- 将现有 RAG、LLM Gateway、MCP、Skill、Voice 和企业服务接入上述平台协议；具体业务能力通过 Adapter 或 MCP transport 插件接入。
- 增加基座控制面 API/前端与 contract tests，提供一个 Fake Service 作为跨模块验收样例。

## Capabilities

### New Capabilities

- `agent-execution`: Agent Run/Step/Action 的持久化执行、暂停、恢复、幂等、预算和状态查询。
- `capability-broker`: 统一能力目录、类型化输入输出、Transport、版本、健康状态和执行边界。
- `agent-governance`: 租户身份、资源授权、风险策略、Secret reference、审批和审计。
- `agent-lifecycle`: Agent Definition、Release、评测门禁、灰度、激活和回滚。
- `agent-triggers`: 签名事件、订阅、去重、预算限制和异步 Agent Run 触发。

### Modified Capabilities

- `admin/pages`: 后台从单纯管理 Tools/Skills/MCP 扩展为管理 Agent、Capability、Policy、Release、Run 和 Audit。

## Impact

- 影响 `backend/packages/agent-core` 的 harness 和运行状态、`backend/packages/shared` 的平台数据模型与 Store、`backend/apps/api` 的装配/API、`backend/packages/eval` 的发布门禁，以及 `frontend/` 管理台。
- 可能新增 `backend/packages/platform` 或按平台原语拆分共享包；底层仍复用 LangGraph、Postgres、RabbitMQ、Redis、Langfuse 和现有 LLM Gateway。
- 现有 RAG、MCP、Skill、Voice 和 Webhook 不删除，先通过兼容 Adapter 接入；企业服务 Adapter 的具体传输可以是 HTTP、SDK、gRPC、MCP 或 MQ。
- 现有 `/chat/stream`、`/chat/resume` 和 SSE 事件保持兼容；新增平台事件和 API 采用增量方式，旧前端可以忽略未知事件。
- 数据库需要新增平台状态、策略、版本、触发器和审计表；迁移必须支持旧数据继续运行。

## Non-goals

- 不在本变更中接入某个具体生产 CRM、ERP 或工单产品；Fake Service 只用于验证基座契约，真实服务接入作为后续应用变更。
- 不实现通用的 OpenAPI 到 Agent 的全自动业务建模；工具的业务语义、风险和验证规则仍需明确声明。
- 不替换 LangGraph，也不继续增加更多 Agent 策略；策略只是 Execution Kernel 的可插拔决策实现。
- 不实现跨服务分布式事务、自动补偿所有业务动作或保证外部系统绝对 exactly-once。
- 不在首期实现完整 SSO、Vault/KMS 产品和多区域容灾；只定义可替换接口和单区域可靠性边界。
- 不以新增页面数量或支持服务数量作为目标，重点是同一基座能承载不同能力并保持治理一致。
