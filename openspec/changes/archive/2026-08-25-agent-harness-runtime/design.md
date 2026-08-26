# agent-harness-runtime — 设计

## 现状 → 目标

```
现状（路由选图）                       目标（harness 底座 + 单循环）
┌──────────┐   ┌───────────────┐      ┌────────────────────────────┐
│ routing  │──▶│ CoT graph     │      │ routing（保留，仅定 policy）│
│ (intent) │   │ ReAct graph   │      │        │                   │
│          │   │ PlanExec graph│      │        ▼                   │
│          │   │ MultiAgent    │      │ ┌──────────────────────┐   │
└──────────┘   └───────────────┘      │ │  harness loop (一图) │   │
  四图各持：消息重建/工具循环/prompt    │ │  step ⇄ step … → END │   │
                                      │ └──────────────────────┘   │
                                      │  组件：context/permissions/ │
                                      │  subagent/events/runs      │
                                      └────────────────────────────┘
```

## 决策

### D1: 保留 LangGraph 作为执行底座，而非裸 asyncio 循环

**决定**：统一 loop 仍用 LangGraph 建**一张**自循环图；harness 组件（context/permissions/subagent/events/runs）为框架无关的纯 Python 模块。

**理由**：Postgres checkpointer（断点续跑）、HITL `interrupt`/`Command(resume=)`、trace callbacks 三项既有资产全部挂在 LangGraph 上；裸循环需重造这三者，风险与工作量远超收益。组件层不依赖 LangGraph，未来若更换执行引擎组件可整体平移。

**代价**：接受 LangGraph 的 state 合并语义（Annotated reducer）；`messages` 用「全量覆盖」reducer（每步由 step 节点写入完整数组），避免增量合并歧义。

### D2: 单节点自循环 step，并行执行全部 tool_calls

`step` 节点单轮职责（伪码）：

```python
async def step(state):
    messages = state["messages"]                      # 唯一事实源
    system = policy.build_system(state)               # 策略=配置注入
    ctx = context_manager.fit(system, messages)       # 超预算则压缩
    resp = await llm.chat(ctx, tools=schema(unlocked))
    calls = resp.tool_calls
    if not calls:
        return {"messages": +assistant_msg, "final_answer": resp.content, "done": True}
    results = await asyncio.gather(*[
        permissions.check(c) or tool_registry.call(c) for c in calls
    ], return_exceptions=True)                        # 并行执行
    return {
        "messages": +assistant_msg + [tool_result(r) for r in results],  # 按 call 顺序回灌
        "iterations": +1,
    }
```

路由边：`done or error or iterations>=max → END`，否则回 `step`。

**实现细化（interrupt 重入安全）**：一个逻辑 step 落为四个图节点——`step`（LLM 调用）、
`act`（权限门禁 + 并行执行 + 回灌）、`compact`（上下文预算检查与压缩，独立更新便于事件投影对齐）、
`hitl_gate`（plan 首步计划确认）。原因：LangGraph 的 `interrupt()` 恢复语义会从节点头重入，
若 LLM 调用与权限中断同节点，恢复时会重复执行一次 LLM 调用；拆分后所有中断都发生在
任何副作用之前（act 头部统一 gate），重入零重复成本。迭代上限在 `step` 入口判定。

### D3: 策略降级为 policy（prompt 组装器 + 可选计划前缀）

| 旧图 | 新 policy | 迁移方式 |
|---|---|---|
| CoT | `cot` | 纯 system prompt（现有 `cot.system` 提示词复用） |
| ReAct | `react` | system prompt（`react.system`）+ Critic 逻辑并入 prompt（自评后作答） |
| Plan-Execute | `plan` | 首步注入「先列计划」前缀指令；计划步骤作为首条 assistant 消息进入 transcript，后续循环按计划执行，无需专用图状态 |
| Multi-Agent | `plan` + subagent | 计划步骤中由模型自行调用 `spawn_subagent` 并行派工，删除 fan-out 图及其 `agent_*` 状态字段 |

旧 `plan_tasks/plan_results/agent_results/tool_history` 等状态字段全部删除；`plan` 事件从 policy 首步产出的计划消息投影，`agent_started/agent_finished` 从 subagent 工具生命周期投影。

### D4: 上下文压缩（compaction）

- **预算估算**：无 tokenizer 依赖，`len(text)//3 + 消息数×4` 的启发式（中文 ~1 token/1.5 字符的经验值），可被 settings 覆盖；不引 tiktoken（避免新依赖与模型绑定）。
- **触发**：`估算(system + transcript) > context_budget × compact_threshold(默认0.8)` 时在 step 开始处压缩。
- **压缩动作**：保留 system + 最近 `keep_recent(默认6)` 条消息；更早消息一次 LLM 摘要为 `[compact] 会话前情摘要` 注入 user 消息；压缩后必须满足预算，不满足则再砍半重试（不递归摘要摘要）。
- **事件**：发 `context_compacted {before, after, dropped_messages}`；写入 run 记录 `compactions += 1`。

### D5: 子代理

`spawn_subagent` 注册为元工具（tier=meta，默认 unlocked）：入参 `{goal, tools?: [names]}`；执行时以 `AgentRuntime` 嵌套 `run_stream` 派生隔离 thread（独立 thread_id、独立 trace span、受限工具集=入参 ∩ 当前 unlocked）；深度限制 1——子代理 transcript 中不注入 meta 工具 schema；超时 `subagent_timeout_sec`。返回 `{ok, answer, citations}`，引用合并进父 run 的 citations。

### D6: SSE 事件模型 v2（破坏性重设计）

**事件集**（`shared/schemas.py` ChatEvent 重写）：

| 事件 | 载荷 | 替代旧事件 |
|---|---|---|
| `run_started` | run_id, session_id, thread_id, strategy, routing, activated_skills, trace_id, langfuse_url | intent + strategy + skill_start/skill_end |
| `thought` | text | thought |
| `plan` | steps | plan |
| `tool_call` | call_id, name, arguments, agent? | tool_start |
| `tool_result` | call_id, name, ok, error_code?, agent? | tool_end |
| `agent_started` / `agent_finished` | agent, goal, ok? | agent_start / agent_end |
| `citation` | citations | citation |
| `message_delta` | text | token |
| `context_compacted` | before, after, dropped_messages | （新） |
| `run_finished` | status, answer, citations, plan_steps, usage{prompt_tokens,completion_tokens,steps,compactions}, run_id, trace_id, langfuse_url | final |
| `run_failed` | message, run_id, trace_id | error |
| `hitl_required` | kind, payload, run_id, trace_id | hitl |

**关键改进**：`tool_call`/`tool_result` 以 `call_id`（即 LLM 返回的 tool_call id）关联——并行执行下前端可精确配对每个工具卡的开始/结束/成败；`run_started` 一次携带全部路由与预激活信息，替代三个碎片事件；`run_finished` 自带 usage 终值。

**投影单点**：`harness/events.py` 从 transcript 增量产出全部事件（唯一出口）；策略与 loop 节点不直接 yield。skill 预激活是 loop 前的瞬时动作，结果并入 `run_started` 载荷。

**消费端同步迁移**：前端 `useConversation` 归约器、`ChatView` 过程区（工具卡按 call_id 建 map 配对）、`eval_api.py`（trajectory 数 tool_result、generation 读 run_finished.answer）一次切到 v2，不做双发兼容层。

### D7: 权限引擎与运行登记

- 权限模式按工具名配置（settings + DB 覆盖）：`allow(默认) / ask / deny`。`ask` 在执行前 `interrupt()`，走 HITL 恢复通道（v2 事件 `hitl_required`，kind=`tool_permission`）；`deny` 直接回灌 `ok:false, error_code:"permission_denied"` 结果（模型可据此改道）。
- `agent_runs` 表：`(id, tenant_id, session_id, status, strategy, steps, prompt_tokens, completion_tokens, compactions, error, created_at, ended_at)`。`run_stream` 开始写 `running`，终结路径（run_finished/run_failed/hitl_required）统一经 finally 写终态，保证无悬挂 running 行（进程崩溃遗留行由查询侧按超时视作 failed，不做后台清理任务——Non-goal）。

## 风险与对策

| 风险 | 对策 |
|---|---|
| 策略行为回归（尤其 Plan-Execute 计划语义） | 迁移前后各跑一遍 DeepEval trajectory/generation 基线对比；smoke 全绿 |
| 并行工具调用引发既有工具竞态 | 幂等缓存已有；写类工具（webhook POST）默认标 `sequential` 前缀串行执行 |
| 压缩丢关键信息致答案劣化 | 保留最近 6 条 + 摘要含工具结论要点；压缩事件对用户可见可观测 |
| 前端/eval 消费端与后端事件不同步切齐 | 事件类型集中在 `shared/schemas.py` 与 `api/chat.ts` 两处单一事实源；迁移顺序后端先行、前端/eval 同一提交内跟齐，smoke 覆盖端到端流 |
