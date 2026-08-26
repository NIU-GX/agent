## Purpose

定义 harness 运行事件模型 v2 与 SSE 投影契约：事件按运行生命周期语义建模、以 call_id 关联工具调用、由 transcript 增量单点投影产出，替代旧的事件集（token/tool_start/tool_end/intent/strategy/final/error/hitl/skill_*）。

## ADDED Requirements

### Requirement: v2 事件集
SSE 事件 SHALL 采用 v2 事件集：`run_started`（run_id、session_id、thread_id、strategy、routing、activated_skills、trace_id、langfuse_url）、`thought`、`plan`、`tool_call`（call_id、name、arguments）、`tool_result`（call_id、name、ok、error_code?）、`agent_started` / `agent_finished`（agent、goal、ok?）、`citation`、`message_delta`、`context_compacted`（before、after、dropped_messages）、`run_finished`（status、answer、citations、plan_steps、usage、run_id、trace_id、langfuse_url）、`run_failed`（message、run_id、trace_id）、`hitl_required`（kind、payload、run_id、trace_id）。旧事件类型 MUST 全部移除，不提供双发兼容层。

#### Scenario: 一次运行的完整事件序列
- **WHEN** 一次运行含 1 个计划消息、1 步工具调用、最终文本答案
- **THEN** SSE 依次出现 run_started → plan → tool_call → tool_result → message_delta(多个) → run_finished，run_finished 载荷含 usage 终值与答案

#### Scenario: 失败路径事件
- **WHEN** 运行中途发生不可恢复错误
- **THEN** SSE 出现 run_failed（含 message 与 run_id）且不再有 run_finished

### Requirement: 工具调用以 call_id 关联
`tool_call` 与 `tool_result` SHALL 以 `call_id`（LLM 返回的 tool_call id）关联；同一调用 MUST 先发 `tool_call` 后发对应 `tool_result`，并行执行下不同调用的两组事件允许交错，消费端凭 call_id 精确配对，不依赖事件到达顺序。

#### Scenario: 并行工具事件配对
- **WHEN** 单步 3 个工具并行执行，事件交错到达
- **THEN** 消费端按 call_id 将 3 组 tool_call/tool_result 各自配对，每组的 result.ok 正确反映该工具成败

### Requirement: run_started 承载路由与预激活
运行开始时 SHALL 恰好发一次 `run_started`，一次携带路由决策（strategy/routing/skills）与 skill 预激活结果；skill 激活不再产生独立事件。

#### Scenario: 预激活技能并入首事件
- **WHEN** 运行前预激活 2 个 skill
- **THEN** run_started.activated_skills 含这 2 个名称，SSE 流中不出现任何 skill_* 事件

### Requirement: 事件单点投影
全部运行事件 SHALL 由统一投影器从 transcript 增量产出：assistant 文本→message_delta、tool_call→tool_call/tool_result、计划消息→plan、子代理调用→agent_started/agent_finished。策略与循环节点 MUST NOT 直接产出对外事件；运行级事件（run_started/run_finished/run_failed/hitl_required）由 runtime 层产出。

#### Scenario: 投影与执行解耦
- **WHEN** 更换 policy（cot → plan）执行同一类含工具调用的任务
- **THEN** 事件产出逻辑零改动，事件序列仅因模型行为差异而不同
