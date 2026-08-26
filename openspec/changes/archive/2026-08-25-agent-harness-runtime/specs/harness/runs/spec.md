## Purpose

定义运行登记（run registry）契约：每次运行的一等记录——状态机、度量采集与终态保证，为观测、评测与失败恢复提供数据基础。

## ADDED Requirements

### Requirement: 运行状态机
每次 `run_stream` 调用 SHALL 在 `agent_runs` 表登记一行：开始时置 `running`，终结路径（正常 final / error / HITL 中断）MUST 各自写入对应终态 `succeeded / failed / awaiting_hitl`。终态写入 MUST 经终结兜底（finally 语义）保证，任何异常路径不得遗留悬挂 running 行（进程崩溃遗留由查询侧按超时视作 failed，不设后台清理）。

#### Scenario: 成功路径终态
- **WHEN** 一次运行正常产出 final 事件
- **THEN** agent_runs 对应行为 succeeded，ended_at 非空

#### Scenario: 异常路径终态
- **WHEN** 运行中途抛出未捕获异常
- **THEN** 对应行为 failed 且 error 字段含异常摘要，不残留 running

#### Scenario: HITL 中断终态
- **WHEN** 运行因 ask 权限或计划审批中断等待人工
- **THEN** 对应行为 awaiting_hitl，恢复执行后开新行记录恢复段

### Requirement: 运行度量
运行记录 SHALL 采集：策略、步数（iterations）、prompt/completion token 用量（从 LLM 响应聚合，含子代理计入）、压缩次数、起止时间。度量 MUST 不因采集失败影响运行本身（采集异常降级为零值并记日志）。

#### Scenario: 度量聚合
- **WHEN** 一次运行 3 步各消耗 prompt 100/completion 50 token，另有一次子代理消耗 200/80
- **THEN** 记录 prompt_tokens=500、completion_tokens=230、steps=3、compactions=0

### Requirement: 隔离与索引
记录 MUST 含 tenant_id 与 session_id 并按主体隔离访问；表 SHALL 建立 `(tenant_id, session_id, created_at)` 与 `(status, created_at)` 索引。

#### Scenario: 跨租户不可见
- **WHEN** 租户 A 的主体查询含租户 B session 的 run 记录
- **THEN** 查询结果不含租户 B 的任何行
