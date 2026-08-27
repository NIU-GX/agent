## Context

当前仓库的 `agent-core` 已有基于 LangGraph 的 harness、ToolRegistry、HITL、上下文压缩和 Trace；`shared` 已有租户、知识库、Run、用量和能力 Store；RAG、LLM Gateway、MCP、Skill 与 RabbitMQ 也已经是可复用的基础设施。现状的主要问题是这些能力之间缺少统一的平台对象和边界，运行时仍然以某个对话或某类工具为中心。

## Goals / Non-Goals

**Goals:**

- 建立不依赖具体业务的 Run/Step/Action 执行内核。
- 用统一 Capability 契约屏蔽 HTTP、SDK、gRPC、MCP、MQ 等 Provider 差异。
- 将身份、策略、Secret、审批、审计从具体工具实现中抽离。
- 用 Agent Definition/Release 管理配置快照、评测、灰度和回滚。
- 让人工对话、Webhook、消息和定时任务共享同一执行链路。

**Non-Goals:**

- 不在基座中包含 CRM、ERP、工单等业务领域模型。
- 不强制所有 Provider 使用 MCP，也不把 MCP 视为安全边界。
- 不要求一次性重写当前 harness、RAG 或现有 Webhook；采用兼容适配和渐进迁移。

## Decisions

### D1：以平台原语组织模块

将职责划分为以下边界：

```text
agent-core       Execution Kernel + decision loop
agent-integrations  Service Adapter + transport providers
shared           Platform entities + stores + schemas
agent-eval       Release quality gates + replay evaluation
apps/api         Control plane + Run API + SSE projection
rag/voice        Capability providers, not platform core
```

若新包会造成当前 workspace 过度拆分，可以先在现有包内按相同目录边界落地；对外协议和依赖方向保持不变。核心原则是平台内核不能反向依赖某个具体企业服务、RAG 实现或 MCP SDK。

### D2：统一 Capability 契约，Transport 作为实现细节

定义 `CapabilityManifest`，至少包含稳定 ID、版本、输入/输出 Schema、风险级别、副作用类型、权限范围、资源选择器、验证器和 Transport 标识。定义 `CapabilityProvider` 协议，支持以下实现：

```text
BuiltinProvider       当前内置计算/RAG 等能力
ServiceAdapter        领域语义适配器，内部可调用 HTTP/SDK/gRPC
McpProvider            对外部 MCP Server 的受控代理
SkillProvider          Skill 指令和能力声明
Event/HumanProvider    事件确认或人工审批
```

模型只能看到 CapabilityManifest 的业务层字段。`url`、headers、Token、连接池和 MCP session 由 Provider/Transport 管理。MCP 只承担发现和调用协议，所有 Provider 都必须经过同一个 Broker、Policy Enforcement Point 和 Action Executor。

### D3：Capability Broker 分成发现、授权和执行三步

一次调用的边界固定为：

```text
Discover catalog
    -> Resolve Agent Release allowlist
    -> Policy decision (tenant/principal/resource/risk)
    -> Validate input
    -> Create Action
    -> Provider invoke
    -> Validate output and verify state
```

现有 ToolRegistry 作为兼容 PEP 保留，但逐步将其从“工具注册表”收敛为 Broker 的一个实现。L0/L1 渐进披露只影响模型可见性，不替代最终授权。

### D4：Execution Kernel 使用持久化状态机

Run、Step 和 Action 分别表示一次任务、一个决策阶段和一个可审计的能力调用。平台状态机为：

```text
Run:    queued -> running -> waiting_approval -> succeeded/failed/cancelled
Action: planned -> approved -> executing -> verifying -> succeeded/failed
                                  \-> unknown -> verifying -> succeeded/failed
```

Postgres 保存事实状态和唯一幂等键；LangGraph checkpoint 保存决策上下文；RabbitMQ 负责异步唤醒；Langfuse 保存详细 Trace。Action 的状态更新必须带版本条件，消费者重复投递不能重新执行已完成 Action。

目标服务无法保证 exactly-once 时，平台对外承诺的是“平台动作至多发起一次；结果未知必须先验证，不能盲目重试”，并把业务补偿留给 Adapter 声明。

### D5：Policy Decision Point 与执行器分离

Policy Decision Point 只负责基于不可变输入返回 allow/ask/deny 和命中规则。Policy Enforcement Point 在 Action 创建和 Provider 调用前各执行一次，防止运行过程中权限变化被绕过。审批决定与策略版本落库，恢复时重新校验动作状态但不重新创建动作。

策略使用 deny-by-default：读取可以配置默认 allow，写入和破坏性动作默认 ask 或 deny。资源选择器由平台解析，模型不得通过参数伪造 tenant_id、principal_id 或连接身份。

### D6：Secret 只通过引用解析

Connection 保存 Provider 类型、租户绑定和 Secret reference。`SecretProvider` 提供短生命周期凭证，执行层负责注入；任何模型消息、SSE、审计和 Trace 只能接收脱敏结果。首期使用环境变量/本地 SecretProvider 验证边界，接口兼容后续 Vault/KMS/OAuth 实现。

### D7：Agent Definition 与 Release 是控制面对象

Agent Definition 是可编辑的逻辑配置；Release 是冻结后的运行快照，包含 model、prompt、capability allowlist、policy、knowledge scope、triggers 和 budgets。运行时只绑定 Release，不直接读取正在编辑的配置。

Release 状态使用 draft -> evaluating -> staged -> active -> deprecated/rolled_back。`agent-eval` 负责离线评测、Trace replay 和回归门禁；API 只允许通过门禁的版本进入 active。灰度按租户/主体/比例在 Run 创建时确定，并写入快照。

### D8：Trigger 只创建 Run，不直接执行 Action

Webhook、消息和定时任务统一先变成 `TriggerEvent`，经过签名、时间窗口、租户映射和 event_id 去重后创建 Run。事件正文是非可信任务数据，只能影响上下文，不能修改 Release、Capability allowlist、Policy 或预算。

### D9：API 和 SSE 只做兼容扩展

新增平台 API 采用 `/api/v1/agents`、`/api/v1/capabilities`、`/api/v1/runs`、`/api/v1/actions`、`/api/v1/policies`、`/api/v1/releases` 和 `/api/v1/triggers` 资源模型。现有 `/chat/stream` 和 `/chat/resume` 通过 Run API 适配，不删除当前 SSE 事件；新的 Run/Action 事件必须允许旧客户端忽略。

### D10：通过 Reference Provider 验证抽象

Fake Service 作为确定性 Reference Provider，模拟读取、写入、版本冲突、超时、重复投递和敏感响应。它不是平台业务功能，而是测试所有平台契约的公共夹具。未来接入真实企业服务时，只需实现同一 Provider/Manifest contract tests。

## Risks / Trade-offs

- [平台抽象过早] → 先只实现 Run、Capability、Policy、Action、Release 五个核心对象，并用 Fake Service 验证；不做全量业务建模。
- [保留旧 ToolRegistry 造成双重路径] → 先让 Broker 包装旧 Registry，增加统一 Action 记录，再逐类迁移 Provider，避免一次性重写。
- [MCP Provider 绕过平台权限] → MCP 仅作为 Transport，Broker 统一执行授权、预算、脱敏和审计；禁止 Agent 直连 MCP session。
- [跨服务动作无法原子提交] → 使用 Action 状态机、写后验证和 Adapter 补偿声明；unknown 状态转人工，不伪造成功。
- [策略错误阻断正常任务] → 策略决定记录命中规则，提供 Fake Provider 的正反向矩阵和 staged Release 验证。
- [历史运行缺少 Release] → 对现有 Run 写入 `legacy` Release/策略引用，保持旧数据可查询，不回填虚假的版本快照。

## Migration Plan

1. 新增平台领域模型和只读 Store/查询 API，不改变当前 ToolRegistry 行为。
2. 将现有 `agent_runs` 与 harness 输出映射为 Run/Step/Action，保留旧字段和 SSE 投影。
3. 接入 Capability Broker 的只读路径，先包装 RAG、calculator、MCP 和 Webhook，验证发现/授权/执行分层。
4. 接入 Policy、SecretProvider、Approval 和审计，再打开 Fake Service 写操作；默认所有新增写能力为 deny。
5. 引入 Agent Definition/Release 和评测门禁，旧 Agent 使用自动生成的 legacy Release。
6. 接入 Trigger Runtime 和异步 Run 恢复，完成重复事件、消费者重启和动作 unknown 测试。
7. 用真实 B 端服务创建独立应用变更，不能将具体服务模型回灌到基座核心。

## Open Questions

无影响基座边界的开放问题。首个真实企业服务、认证产品和业务操作应在后续应用变更中选择。
