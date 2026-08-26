# agent-harness-runtime

## Why

当前 `agent-core` 是「四张 LangGraph 策略图 + 路由选图」的架构：CoT / ReAct / Plan-Execute / Multi-Agent 各自独立建图，逻辑重复（每个策略都在手工重建消息、手工拼 system prompt、手工处理工具循环），且存在结构性短板：

- **每轮只执行一个工具**：ReAct 图每步仅取 `tool_calls[0]`，模型给出的并行调用被丢弃，多步任务吞吐低；
- **消息历史不是唯一事实源**：每轮从 `tool_history` 手工重建 OpenAI 消息数组，重建逻辑分散在四个策略里、彼此不一致，长对话精确性无保障；
- **无上下文预算管理**：transcript 无限增长，长会话必然撞上下文窗口，没有压缩/淘汰机制；
- **多代理是固定 fan-out 图**而非可组合的子代理能力，无法在任意策略里按需派生隔离上下文的子任务；
- **无运行级登记**：一次 run 的状态（running/succeeded/failed/awaiting_hitl）、步数、耗时、token 用量没有一等记录，观测与恢复都靠旁路拼接；
- **SSE 事件模型历史包袱重**：`tool_start/tool_end` 无调用级关联（并行执行后无法配对）、`intent`/`strategy` 两事件信息重叠、skill 事件为瞬时预激活专设。

目标：把 agent-core 改造成**完整的 harness 底座 + 统一 agent loop 完整运行时**——单一消息驱动主循环作为唯一执行内核，策略降级为循环之上的「提示策略配置」，上下文管理 / 权限门禁 / 子代理 / 事件投影 / 运行登记成为 harness 的一等组件。**不保留旧契约**：SSE 事件模型、前端消费端、eval 事件监听同步重设计，旧 checkpoint 数据直接废弃。

## What Changes

- **统一主循环（loop graph）**：四张策略图合并为一张自循环图——单节点 `step`：组装消息 → LLM 调用 → **并行执行全部 tool_calls** → 按 `tool_call_id` 顺序回灌结果 → 无工具调用或触发停止条件时终结。停止条件：无 tool_calls、`max_iterations`、不可恢复错误。
- **Transcript 为唯一事实源**：`AgentState` 以 `messages`（OpenAI 风格消息数组）为核心，工具结果只 append 不重建；`tool_history`/`plan_tasks`/`agent_results` 等旧投影字段全部删除。
- **上下文管理器**：token 预算估算 + 超限自动压缩（compaction）——保留 system 与最近 N 轮，将更早的轮次经 LLM 摘要为一条 compacted 消息；压缩产生 `context_compacted` 事件并写入运行记录。
- **策略即配置**：CoT / ReAct / Plan-Execute 改为 prompt policy（system prompt 模板 + 计划模式前缀），在同一个 loop 上注入；路由节点保留（AUTO 时定 policy，非 AUTO 直接注入）。
- **子代理工具 `spawn_subagent`**：元工具派生嵌套 harness loop——隔离上下文、受限工具集、独立 trace span、深度限制 1 层；Multi-Agent 策略迁移为「计划 + 子代理并行执行」的 policy 组合，删除专用 fan-out 图。
- **权限引擎**：工具级权限模式 `allow / ask / deny`（默认 allow，危险工具可配 ask），`ask` 走 interrupt 通道；保留 ToolRegistry 既有门禁（解锁/幂等/JSON Schema 校验）作为内层防线。
- **运行登记（run registry）**：新增 `agent_runs` 表与 store：run 级状态机（running → succeeded/failed/awaiting_hitl）、步数、耗时、token 用量、压缩次数；`/chat/stream` 全自动登记，失败与 HITL 中断均有终态。
- **SSE 事件模型 v2（破坏性重设计）**：事件收敛为运行生命周期语义——`run_started`（合并 intent+strategy+skill 预激活）、`thought`、`plan`、`tool_call`/`tool_result`（以 `call_id` 关联，天然支持并行配对）、`agent_started`/`agent_finished`、`citation`、`message_delta`、`context_compacted`、`run_finished`（含 status/usage）、`run_failed`、`hitl_required`。删除 `token`/`tool_start`/`tool_end`/`intent`/`strategy`/`skill_*` 旧类型。
- **消费端同步重写**：前端 `api/chat.ts` 类型 + `useConversation` 事件归约器 + `ChatView` 过程区渲染（按 call_id 配对工具卡）；`eval_api.py` 的事件监听同步迁移。

## Capabilities

### New Capabilities

- `harness/loop`: 统一 agent loop 运行时——消息驱动自循环、并行工具执行、停止条件、迭代上限、错误恢复。
- `harness/context`: transcript 事实源契约、token 预算估算、超限压缩与压缩后语义。
- `harness/subagent`: 子代理派生工具——隔离上下文、受限工具集、深度限制、结果合并。
- `harness/permissions`: 工具权限模式引擎与 ask 中断（interrupt 复用）。
- `harness/events`: SSE 事件模型 v2 与 transcript 单点投影契约。
- `harness/runs`: 运行登记——状态机、度量采集、终态保证。

### Modified Capabilities

- `chat/history`（多轮会话的前端状态模型）：事件归约器迁移到 v2 事件集，按 `call_id` 配对工具过程。
- `chat/message-rendering`（流式增量渲染 / 过程与错误可见性）：token→`message_delta`、final→`run_finished`、error→`run_failed` 的渲染适配。

## Impact

- **后端 agent-core**：`runtime.py` 重构（单图 + policy 注入 + run 登记）；`strategies/` 四建图模块删除、能力迁入 `policies/` 与 `harness/`；`state.py` 以 `messages` 为核心重写；新增 `harness/`（loop / context / permissions / subagent / events / runs）子包。`tools/registry.py`、`skills/`、`nodes/`、`prompts.py` 不动。
- **SSE 契约（破坏性）**：`/chat/stream` `/chat/resume` 请求结构不变、**响应事件集整体替换为 v2**；`shared/schemas.py` ChatEvent 类型重写。
- **前端**：`api/chat.ts`（事件类型）、`useConversation.ts`（归约器重写）、`ChatView.vue`（过程区工具卡按 call_id 配对、中断/失败态）。不涉及其他页面。
- **eval**：`eval_api.py` 监听的事件名迁移（trajectory 统计 tool 步数、generation 收 final 答案改读 `run_finished`）。
- **数据库**：新增 alembic migration 一张 `agent_runs` 表（含 `(tenant_id, session_id, created_at)` 与 `(status, created_at)` 索引）。
- **数据废弃**：旧 langgraph checkpoint thread 数据不迁移（开发期数据，直接开新 thread）；localStorage 前端事件缓存无残留依赖。

## Non-goals

- 不做多 run 并发调度器 / 队列（run 登记仅做状态与度量，不引入新 worker）。
- 不做流式 tool 结果（工具仍整体返回后回灌）。
- 不做跨会话记忆 / 长期记忆（compaction 仅解决单会话上下文窗口问题）。
- 不替换 LiteLLM 网关与 Langfuse 追踪链路。
- 不改 ToolRegistry 门禁与渐进披露机制（权限引擎在外层叠加，不替代）。
- 不实现 A2A / 跨进程 agent 协议（子代理仅进程内嵌套 loop）。
- 不做旧 checkpoint / 旧 SSE 事件的迁移或双发兼容层。
