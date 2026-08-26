# agent-harness-runtime — 验证记录

日期：2026-08-25 · 环境：Windows 11 / Python 3.12 (.venv) / Node (frontend)

## 自动化验证（本机已执行）

### 本次 `/opsx:apply` 补跑（2026-08-25）

本地可写临时目录下执行：

```
.venv/Scripts/python.exe -m pytest tests -q --basetemp .pytest-tmp
→ 156 passed, 1 failed
```

失败仍为存量 `tests/test_tool_store.py::test_registry_sync_webhook_and_catalog`：测试直接调用
未解锁的 optional webhook，而 ToolRegistry 的渐进披露门禁按设计返回 `ok:false`；回到 main
基线复跑同样失败。本次变更新增/改写测试集 57 项全部通过。

仓库本地 smoke 与 mock 评测：

```
.venv/Scripts/python.exe scripts/smoke_import.py
→ smoke ok
.venv/Scripts/python.exe scripts/run_eval.py --mode mock --kind all --fail-under ...
→ retrieval / trajectory / generation 全部 1.000，failures=[]
.venv/Scripts/python.exe scripts/verify_migration_sqlite.py
→ 两个 SQLite 迁移分支 PASS
```

`scripts/smoke_import.py` 已同步到 harness/policies 新架构；不再导入已删除的
`agent_core.strategies`。

### pytest（后端全量）

```
.venv/Scripts/python.exe -m pytest tests -q
→ 155 passed, 1 failed, 3 warnings
```

唯一失败：`tests/test_tool_store.py::test_registry_sync_webhook_and_catalog`
**存量问题，与本次改造无关**——已用 `git stash -u` 回到 main 原点复跑确认同样失败
（原因：webhook 工具 tier=optional，测试未解锁即调用，被渐进披露门禁拦截；
属于测试自身缺陷，修复超出本变更范围，建议单独开 fix）。

本次新增/改写的测试文件：

| 文件 | 覆盖 |
|---|---|
| tests/test_harness_events.py | v2 事件集、投影器（工具配对/缓冲定性/计划/子代理/压缩载荷/历史锚点）|
| tests/test_harness_loop.py | 两轮工具→作答、单步终结、迭代上限强制收尾、并行墙钟<0.25s、异常不扩散、非法 JSON 回灌、串行 webhook 分波、LLM 失败写 error |
| tests/test_harness_context.py | 预算内零开销、压缩保留最近 6 条逐字、[compact] 标记、砍半重试、事件载荷三字段 |
| tests/test_policies.py | 三 policy system 组装、plan 首步计划指令、multi_agent→plan(delegation) 映射 |
| tests/test_runtime_v2.py | run_stream 完整 v2 序列、run_failed 路径、plan+HITL 中断与恢复、multi_agent 请求 spawn_subagent 可见 |
| tests/test_subagent.py | 隔离 transcript、子目录无 meta 工具、引用合并去重、用量聚合、深度拒绝 subagent_depth、超时 subagent_timeout、白名单∩unlocked |
| tests/test_permissions.py | 三态解析、动态覆盖即时生效、deny 不执行、ask interrupt→批准执行/拒绝回灌 permission_denied、allow 未解锁不可见 |
| tests/test_run_store.py | create/mark_running/finish 状态机、终态幂等、HITL 终态、租户隔离、两组合索引 |
| tests/test_run_tracking.py | 成功/失败/HITL 三路径终态落库 + 流中途异常 finally 兜底 |

### ruff

```
ruff check <本次新增/修改文件>  → All checks passed!
```

### grep 残留检查（任务 1.1 / 4.2）

```
grep build_react_graph|build_cot_graph|build_plan_execute_graph|build_multi_agent_graph backend → 0 命中
grep tool_start|skill_start|"token" backend → 0 命中
grep tool_start|skill_start frontend/src → 0 命中
```

### alembic 迁移（离线 SQLite 双分支）

Postgres 本机未运行（Docker daemon 未启动），改用 `scripts/verify_migration_sqlite.py`
对迁移链全量执行：

```
[PASS] branch A: empty db -> table created with metrics + indexes   （agent_runs 缺表 → 整建）
[PASS] branch B: legacy pointer table upgraded; running row parked to failed （旧指针表 → 补列/补索引/悬挂 running 归位 failed）
```

⚠️ 部署到 Postgres 前必须执行一次 `alembic upgrade head`（真实 PG 验证待环境）。

### 前端

```
npx vue-tsc --noEmit → 通过（0 错误）
npx vite build      → ✓ built in 7.62s（1860 modules；chunk 体积警告为既有状况）
```

本次补跑 `npx vite build` 同样通过（1860 modules，chunk 体积警告）；`npx vue-tsc --noEmit`
无错误。

## 待环境补跑（PENDING-MANUAL）

以下验证项需要 LLM 网关（LiteLLM Proxy）或完整 compose 栈，本机当前不可用：

1. **DeepEval 三类评测基线对比**（retrieval / generation / trajectory）：
   `POST /api/v1/eval/runs {"kind": ...}` 与改造前分数对比，确认 trajectory/generation 指标不劣化。
   eval_api 已切至 `tool_result` / `run_finished.answer` / `run_started.activated_skills`。
2. **smoke 全项**：`python scripts/smoke_compose_e2e.py --base-url http://localhost:8000/api/v1`
   断言已更新为 SSE v2（run_started 首事件、run_finished 含 usage、rag.diagnostics 先于 run_finished、message_delta 流）。
3. **compose 手测三项**：
   - webhook 写类工具配置 `agent_tool_permissions={"x":"ask"}` → 对话触发中断 → 批准后执行；
   - 并行工具调用过程区各卡按 call_id 独立完成；
   - 含 spawn_subagent 的 multi_agent 对话（agent 卡 + 引用合并展示）。

补查结果：Docker CLI 29.7.2 可用，但连接 `docker_engine` 返回 permission denied，且当前没有
可用的 compose 服务，因此未执行真实 SSE smoke、三项在线评测和 compose 手测。

## 实现偏差说明（已回写 design.md）

- D2 的"单节点 step"落地为 **step / act / compact / hitl_gate 四节点**：
  LangGraph `interrupt()` 恢复语义会从节点头重入，若 LLM 调用与权限中断同节点，
  恢复时会重复一次 LLM 调用。拆分后所有中断发生在任何副作用之前，重入零重复成本。
  行为契约（loop spec 全部 Scenario）不受影响，均有对应自动化测试。
