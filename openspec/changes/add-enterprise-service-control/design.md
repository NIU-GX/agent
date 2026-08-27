## Context

See `proposal.md` for the motivation. 当前 `ToolRegistry` 已能按 Schema、解锁状态和 `call_id` 执行工具，现有动态能力主要是 HTTP Webhook；`PermissionEngine` 已有 allow/ask/deny 和 LangGraph interrupt，`agent_runs`、RabbitMQ、Langfuse 也能提供运行追踪与异步基础。缺少的是企业服务级的连接身份、业务操作契约、持久化动作状态和可恢复执行边界。

## Goals / Non-Goals

**Goals:**

- 让一个真实服务可以通过类型化适配器注册为一组查询/写入工具。
- 让工具调用在租户、主体、服务和操作维度可授权、可审批、可审计。
- 让不确定的写入经过状态查询收敛，避免重试造成重复副作用。
- 让服务事件能够安全地触发可恢复的异步 Agent Run。
- 保持现有人工对话和 SSE 消费端兼容。

**Non-Goals:**

- 首期不做任意 OpenAPI 文档自动生成全部工具；工具仍需人工定义语义和风险。
- 首期不做跨服务分布式事务；跨服务流程只保留动作编排和补偿扩展点。
- 首期不将现有所有 Webhook 改造为连接器。

## Decisions

### D1：增加 Integration Adapter 边界，而不是让 Agent 直接调用 URL

新增 `backend/packages/integrations` 包，定义 `ServiceAdapter`、`ServiceToolDefinition`、`ServiceClient` 和 `SecretProvider` 协议。每个适配器负责把目标服务 API 转换为稳定的业务方法，并返回平台统一的 `ActionResult`。

适配器只接收解析后的业务参数和由平台注入的 `ServiceIdentity`，不能从模型参数取得 URL、Authorization 或租户身份。目标服务返回值先经过适配器的输出 Schema 和敏感字段脱敏，再回到 Agent。

备选方案是继续扩展通用 Webhook：实现快，但无法表达资源版本、写后验证、服务错误分类和租户凭证边界，因此仅作为兼容路径。

### D2：连接器与工具定义分离

连接配置保存服务类型、租户绑定、Secret reference、健康状态和配置版本；工具定义保存服务类型、操作名、输入/输出 Schema、风险级别、权限范围、是否幂等和验证方式。运行时根据租户和主体解析连接器，再将适配器工具注册到 `ToolRegistry`。

数据库保存 Secret reference，不保存明文密钥。首期实现环境变量/本地 SecretProvider，接口为后续 Vault、KMS 或 OAuth token provider 留出替换点。

### D3：动作权限独立于工具可见性

保留现有 L0/L1/L2 渐进式披露，新增 Action Policy 层。工具“可见”不代表“可执行”；最终判定顺序为：租户/主体边界 → 服务连接状态 → 操作风险策略 → 资源范围 → 参数 Schema → 幂等动作执行。

策略记录使用 `tenant_id + principal_id/role + service_type + operation + resource_selector` 作为匹配维度，未匹配的写入和破坏性动作默认为 `ask` 或 `deny`。审批决定持久化，不能只依赖进程内状态。

### D4：使用持久化动作状态机承载写操作

动作状态设计为：

```text
planned -> awaiting_approval -> approved -> executing
                                      ├-> verifying -> succeeded
                                      ├-> failed
                                      └-> unknown -> verifying -> succeeded/failed
```

每个动作具有 `action_id`、`run_id`、`step_id`、`idempotency_key`、资源版本、重试次数、验证结果和错误分类。Postgres 是事实源；Redis 只可用于锁或加速，不能替代动作状态。

同一个租户内的幂等键建立唯一约束。执行前先抢占动作记录，重启或重复消息只能读取已完成结果。发生超时后进入 `unknown`，先执行验证查询；只有验证确认未变更时才允许有限重试。

### D5：查询和写入使用不同的可靠性策略

只读操作可以在 Agent step 内并行执行，并使用短超时和有限重试。写操作按动作顺序串行执行，必须提供幂等能力或显式声明不可重试；不可重试且结果未知时转人工处理。写后验证优先使用适配器声明的读取方法，不用 LLM 判断是否成功。

### D6：事件入口采用签名校验 + Outbox/队列 + 去重

新增服务事件接收接口，使用每个连接的签名 Secret 校验请求体、时间戳和事件 ID。通过校验后在 Postgres 以 `tenant_id + service + event_id` 去重并创建事件记录，再投递到已有 RabbitMQ；HTTP 接口只返回接收/重复状态，不等待 Agent 完成。

事件订阅保存允许的 Agent、工具白名单、资源范围和预算。事件正文作为不可信输入，只能作为任务数据，不能改变策略或解锁工具。

### D7：API 与 SSE 采用增量扩展

新增管理和查询接口：

- `GET/POST /api/v1/integrations`
- `POST /api/v1/integrations/{id}/health`
- `GET /api/v1/integrations/{id}/tools`
- `GET /api/v1/service-actions`、`GET /api/v1/service-actions/{id}`
- `GET /api/v1/service-action-audit`
- `POST /api/v1/service-events/{service_type}`

现有 `/chat/stream` 和 `/chat/resume` 不改变既有事件语义；服务动作过程通过已有工具事件/运行状态表达，审批和动作状态需要展示时新增可忽略的 `service_action_pending`、`service_action_updated` 事件。

### D8：先做 Fake Service，再接真实 B 端服务

首期提供一个内存/HTTP Fake Service，支持资源查询、状态变更、版本冲突、超时和重复请求模拟。真实适配器只选择一个有沙箱环境的企业服务，覆盖两类读取和两类写入，确保可以自动验证审批、重复投递、超时恢复和写后验证。

## Risks / Trade-offs

- [目标服务不支持幂等键] → 通过资源版本、业务唯一键和写后查询降低风险；无法确认时进入 unknown 并转人工，不盲目重试。
- [连接凭证泄露到日志或 Trace] → SecretProvider 注入，统一脱敏器处理异常/响应/审计字段，并增加敏感字段测试。
- [策略匹配错误导致越权或过度阻断] → deny-by-default 只用于写入/破坏性操作，策略决策记录命中规则，Fake Service 做正反向矩阵测试。
- [服务事件重复或乱序] → 数据库唯一约束去重，事件处理保留版本/时间条件；不满足前置条件的事件进入待处理或失败状态。
- [同步聊天请求被长动作占用] → 服务动作使用持久化状态和后台队列；聊天只返回计划、审批和运行指针。
- [首期抽象过度] → 只实现一个适配器和最小通用协议，不做 OpenAPI 全自动生成或多服务事务。

## Migration Plan

1. 添加连接、服务工具、策略、动作、审批、事件和审计表，迁移只新增表和索引。
2. 先部署 Fake Service、连接器协议和只读工具，默认不启用真实写操作。
3. 开启动作状态机和人工审批；旧 Webhook 路径继续保持原行为。
4. 接入一个真实服务的沙箱连接，完成离线测试和 Compose 集成测试后再启用写工具。
5. 开启签名事件入口和后台消费者，逐步增加事件订阅。
6. 发生问题时可禁用连接/工具或将策略切换为 deny；不删除动作审计和历史状态。

## Open Questions

- 首个真实 B 端服务的认证方式和沙箱 API 需要在实现前确认，但不改变本设计的连接器与 SecretProvider 边界。
- 首期真实服务的两个写操作需要根据业务风险选择；只影响适配器工具清单，不改变动作状态机。
