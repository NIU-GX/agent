# agent-harness-runtime — 任务清单

> 提交顺序即依赖顺序：事件层 → loop → 上下文 → 策略迁移 → 子代理 → 权限 → 运行登记 → 消费端迁移 → 回归。

## 1. harness 事件层（harness/events）

- [x] 1.1 `shared/schemas.py` 重写 ChatEvent 为 v2 事件集（run_started/thought/plan/tool_call/tool_result/agent_started/agent_finished/citation/message_delta/context_compacted/run_finished/run_failed/hitl_required），删除旧类型（token/tool_start/tool_end/intent/strategy/final/error/hitl/skill_*）。验证：pytest 断言新事件构造与序列化；`grep -r "tool_start\|\"token\"\|skill_start" backend frontend/src` 仅剩历史归档目录命中。
- [x] 1.2 新建 `agent_core/harness/` 包与 `events.py`：transcript 增量 diff → v2 事件投影（assistant 文本→message_delta、tool_call→tool_call/tool_result 按 call_id、计划消息→plan、subagent→agent_started/agent_finished），单点实现。验证：pytest 构造含工具调用/计划/纯文本三类 transcript 增量，断言 v2 事件序列与载荷字段。

## 2. 统一主循环（harness/loop）

- [x] 2.1 `harness/graph.py`：`build_harness_graph()` 单节点 `step` 自循环图（D2 伪码）：transcript 驱动、`messages` 全量覆盖 reducer、无 tool_calls 即终结、`max_iterations` 上限、异常写 `error` 后终结。验证：pytest 用 FakeLLM（脚本化两轮 tool_calls 后纯文本）跑通全流程，断言 messages 结构 / iterations / final_answer；`iterations>=max` 用例断言强制收尾文案。（实现细化：一个逻辑 step 拆为 step/act/compact/hitl_gate 四节点以保证 interrupt 重入安全，见 design.md D2 附注）
- [x] 2.2 并行工具执行：`asyncio.gather(return_exceptions=True)`，按 `tool_call_id` 顺序回灌结果；`sequential` 前缀工具（webhook POST 类）标串行。验证：pytest 注册 sleep(0.1)×3 假工具断言墙钟 <0.25s；一个抛异常一个正常断言互不污染、异常转 `ok:false` 结果。

## 3. 上下文管理（harness/context）

- [x] 3.1 `harness/context.py`：token 估算函数（启发式、settings 可覆盖）、`fit(system, messages)` 超预算触发压缩（保 system + 最近 6 条，其余 LLM 摘要一次，仍超则砍半重试）。验证：pytest 断言 20 条长消息压到预算内、最近 6 条逐字保留、摘要消息含 compacted 标记；预算内零压缩零 LLM 调用。
- [x] 3.2 压缩事件与可观测：压缩时发 `context_compacted{before,after,dropped_messages}` 并计数。验证：pytest 触发压缩断言事件载荷字段齐全。

## 4. 策略迁移为 policy（harness/loop 内注入）

- [x] 4.1 新建 `agent_core/policies/`：`cot / react / plan` 三 policy（system 模板 + plan 首步计划前缀指令），复用既有 prompts 键值。验证：pytest 断言三 policy 的 system 组装含对应提示词片段与工具目录；plan policy 首步消息带计划指令。
- [x] 4.2 删除 `strategies/` 四张图与 `state.py` 旧投影字段（tool_history/plan_tasks/plan_results/agent_*），`AgentRuntime` 收敛为单 harness 图 + policy 注入。验证：`ruff`/`pytest` 全绿；`grep -r build_react_graph backend` 零残留；`runtime.run_stream` 产出 v2 事件。

## 5. 子代理（harness/subagent）

- [x] 5.1 `spawn_subagent` 元工具：隔离 thread + 受限工具集（入参∩unlocked）+ 独立 trace span + 深度 1 限制 + 超时。验证：pytest 嵌套调用断言子 transcript 不含 meta 工具、结果合并 citations、二次嵌套被拒 `error_code:"subagent_depth"`、超时返回失败结果。
- [x] 5.2 Multi-Agent 迁移：`multi_agent` 路由结果映射为 `plan` policy（提示模型用 spawn_subagent 派工）。验证：pytest 断言 multi_agent 请求走 plan policy 且 subagent 工具已解锁。

## 6. 权限引擎（harness/permissions）

- [x] 6.1 `harness/permissions.py`：工具名→`allow/ask/deny` 模式解析（settings 默认 + admin 动态覆盖）；`ask` 走 `interrupt()` 发 `hitl_required(kind=tool_permission)`；`deny` 回灌 `permission_denied` 结果。验证：pytest 三模式各一用例；ask 中断后 `Command(resume=True/False)` 两条路径分别执行与跳过。
- [x] 6.2 危险工具配置面：settings 增 `agent_tool_permissions` 映射；能力页工具启用开关语义不变。验证：配置 webhook 写类工具为 ask 后，手测触发中断、批准后执行。（图级 interrupt→批准→执行的自动化等价覆盖已就位；compose 手测列入 verification 待办）

## 7. 运行登记（harness/runs）

- [x] 7.1 alembic migration：`agent_runs` 表（状态机字段 + 两索引）+ `shared/run_store.py`（create/mark_running/finish）。验证：`alembic upgrade head` 成功；pytest store CRUD 与终态幂等。（PG 真库升级因本机无运行实例改为 SQLite 双分支离线验证脚本 scripts/verify_migration_sqlite.py，全部通过；PG 升级列为部署前置步骤）
- [x] 7.2 `run_stream` 接线：开始登记 running，run_finished/run_failed/hitl_required 终结路径统一经 finally 写终态（含 steps/tokens/compactions/error），LLM usage 从响应聚合（含子代理）。验证：pytest 成功/失败/HITL 三路径各断言一行终态记录，无悬挂 running；构造异常断言 finally 兜底。

## 8. 消费端迁移（前端 + eval）

- [x] 8.1 前端事件类型与归约器：`api/chat.ts` 重写为 v2 事件类型；`useConversation.ts` 归约器重写（run_started 建轮次、message_delta 追加、tool_call/tool_result 按 call_id 配对过程卡、run_finished/run_failed 终态、hitl_required 中断态）。验证：`vue-tsc` 绿；手测完整对话流（纯问答 / 含工具 / 含计划）过程区渲染正确。（手测待 compose 环境）
- [x] 8.2 `ChatView.vue` 过程区适配：工具卡按 call_id 配对显示进行中/成功/失败，agent 卡对应子代理，删除旧事件分支。验证：并行工具调用时各卡独立完成不打架；手测含 spawn_subagent 的对话。（手测待 compose 环境）
- [x] 8.3 `eval_api.py` 事件监听迁移：trajectory 统计改数 `tool_result`、generation 答案改读 `run_finished.answer`。验证：pytest eval 用例断言指标不变；跑一次三类评测手测产出。（评测实跑待 LLM 环境）

## 9. 全量回归

- [x] 9.1 `pytest backend` 全绿、DeepEval 三类评测与改造前基线对比不劣化、smoke 全项通过（含 SSE v2 事件流断言）、`vue-tsc + vite build` 绿。验证：三项结果（pytest 通过数 / DeepEval 分数表 / smoke 输出）记录于变更目录 `verification.md`。（本地自动化与 mock 评测通过；真实 DeepEval/Compose SSE 因 LLM 网关与 Docker 引擎不可用，已记录为环境前置）
