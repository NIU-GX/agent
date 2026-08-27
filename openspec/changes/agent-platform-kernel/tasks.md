## 1. 平台边界与领域契约

- [x] 1.1 产出平台领域模型和依赖方向 ADR，明确 `Run`、`Step`、`Action`、`Capability`、`Policy`、`Release`、`Trigger` 和 `AuditRecord` 的职责，验证文档中不存在 RAG/MCP/具体业务服务反向依赖核心的设计
- [x] 1.2 在共享 Schema 中定义平台状态、错误码、版本引用、风险级别、Transport 和预算契约，验证 Python 类型检查和序列化覆盖全部枚举值
- [x] 1.3 建立 `agent-core`、能力 Provider、控制面 API 和 Store 的最小接口骨架，验证各包可以独立导入且不引入循环依赖
- [x] 1.4 定义 Reference Fake Provider 的行为契约和测试夹具，验证查询、写入、版本冲突、超时、重复调用和敏感响应均可确定性复现

## 2. Execution Kernel

- [x] 2.1 新增 Run、Step、Action、Checkpoint 和预算数据模型及 Store，验证状态查询、租户隔离、版本条件更新和关联 Trace
- [x] 2.2 新增数据库迁移和索引，验证空库建表、旧库升级、重复迁移和 downgrade 不影响既有表
- [x] 2.3 实现 Run/Action 状态机，验证合法状态推进、非法状态转换、失败终态和取消语义
- [x] 2.4 将现有 `AgentRuntime.run_stream` 接入 Run/Step 记录，验证旧聊天请求仍能收到现有 SSE 事件且每次执行都有 Release/run 关联
- [x] 2.5 将 LangGraph checkpoint、待处理 Action 和预算接入恢复流程，模拟进程重启验证已完成 Action 不重复执行且未完成 Step 可以继续
- [x] 2.6 实现 Action 幂等键和并发抢占，验证同一 `run_id + step_id` 重复投递只产生一次 Provider 调用
- [x] 2.7 实现超时后的 unknown、验证、有限重试和人工接管，使用 Fake Provider 验证未知写入不会盲目重试
- [x] 2.8 实现步骤数、运行时长、成本和取消控制，验证预算耗尽时不会创建新的外部 Action

## 3. Capability Broker

- [x] 3.1 实现统一 `CapabilityManifest`、Provider、Transport 和 invoke 结果契约，验证同一业务能力可由 Fake Provider 和真实 HTTP Provider 替换实现
- [x] 3.2 将现有 ToolRegistry 包装为兼容 Provider，验证 L0/L1/L2 发现语义保留且发现权限与执行权限分离
- [x] 3.3 将 RAG、calculator、现有 Webhook、MCP 和 Skill 接入 Broker 适配层，验证各 Provider 都经过统一 Action 记录和错误归一
- [x] 3.4 实现 Service Adapter Provider 和 `ServiceClient` 边界，验证模型只能传业务参数，不能传 URL、Header、Token、tenant_id 或连接凭证
- [x] 3.5 实现 Capability 版本、启停、健康状态和运行快照，验证新 Run 使用新版本、运行中 Run 继续使用旧版本
- [x] 3.6 实现 Fake Service 的业务能力适配器，验证读取、写入、写后验证、版本冲突和脱敏响应满足统一 contract tests
- [x] 3.7 增加 Capability Broker 的未授权、未解锁、禁用、Provider 不可用和 Schema 错误测试，验证任一失败都不会越过执行边界

## 4. Governance and Trust

- [x] 4.1 实现基于租户、主体、Agent、Capability、操作、资源和环境的 Policy Decision Point，验证 allow/ask/deny 和未匹配写入的 deny-by-default 行为
- [x] 4.2 将策略版本绑定到 Agent Release 和 Action，验证运行过程中策略更新不会修改历史 Action 的判定证据
- [x] 4.3 实现持久化 Approval 请求、审批人、决定时间和参数摘要，接入现有 interrupt/resume，验证审批前无外部副作用
- [x] 4.4 实现 SecretProvider 和敏感字段脱敏器，验证凭证不进入 Prompt、SSE、Agent transcript、普通日志、审计和 Langfuse 内容
- [x] 4.5 实现资源范围校验和目标租户保护，验证模型伪造主体、租户、连接或资源参数时在外部请求前被拒绝
- [x] 4.6 实现 Action Audit Store 和查询模型，验证每个动作可关联 Run/Trace/Release/Policy/Approval，且审计查询遵守租户边界
- [x] 4.7 增加外部服务响应 prompt injection 和恶意事件正文测试，验证不可信内容不能修改工具白名单、策略或 Release

## 5. Agent Definition and Release

- [x] 5.1 实现 Agent Definition 和不可变 Release 数据模型，保存模型、Prompt、Capability、Policy、知识范围、Trigger 和预算引用，验证配置修改只产生新版本
- [x] 5.2 将现有默认 Agent 和聊天入口映射为 `legacy` Release，验证旧会话和旧 Run 可查询且不会伪造历史配置快照
- [x] 5.3 实现 Release 状态机 draft/evaluating/staged/active/rolled_back，验证未通过门禁的 Release 不能进入 active
- [x] 5.4 将现有 retrieval/generation/trajectory/safety eval 绑定到 Release，增加状态变更正确率、未授权动作率、重复副作用率、p95 延迟和单任务成本指标
- [x] 5.5 实现 baseline/candidate 回归报告和发布门禁，验证关键指标退化时保留逐案例证据并阻止激活
- [x] 5.6 实现按租户、主体或比例的灰度路由和回滚，验证新 Run 按灰度规则选版本，已有 Run 不受回滚影响
- [x] 5.7 实现无副作用 Run replay，使用录制结果或 Fake Provider 验证回放不访问真实写接口，并可回流为 badcase

## 6. Trigger Runtime

- [x] 6.1 实现 Trigger 和订阅模型，支持 Webhook、消息和定时触发的统一配置，验证每个订阅绑定 Agent Release、Capability 白名单和预算
- [x] 6.2 实现签名、时间窗口、服务注册和租户映射校验，验证非法或过期事件不会创建 Run
- [x] 6.3 实现 `tenant_id + source + event_id` 去重，验证重复事件最多创建一个业务 Run，并返回已有 run_id 或 duplicate 状态
- [x] 6.4 复用 RabbitMQ 将已验证事件异步投递到 Run 创建/恢复消费者，验证 HTTP 接收接口不等待长任务完成
- [x] 6.5 实现事件正文隔离和受限运行上下文，验证事件不能扩大 Capability、Policy、资源范围或预算
- [x] 6.6 模拟消息重复、乱序、消费者重启和运行中断，验证已确认成功的 Action 不重复执行且 Run 最终状态可查询

## 7. Control Plane API and Frontend

- [x] 7.1 新增 `/api/v1/agents`、`/capabilities`、`/policies`、`/releases`、`/runs`、`/actions`、`/triggers` 的最小 CRUD/查询 API，验证统一鉴权和租户过滤
- [x] 7.2 为现有 capabilities API 增加统一 Manifest、Provider、Transport、风险和健康字段，验证旧字段保持兼容
- [x] 7.3 扩展聊天 SSE 以投影 Run/Action/Approval 状态，验证旧前端忽略新增事件时对话仍然完成
- [x] 7.4 新增 Agent、Capability、Policy、Release、Run 和 Audit 管理视图，验证页面展示版本、状态、策略、审批和 Trace 关联
- [x] 7.5 为 Release 管理增加评测门禁、灰度和回滚操作，验证未通过门禁的版本没有激活入口
- [x] 7.6 修正架构文档中遗留的旧 SSE 事件类型，补充平台控制面/执行面、Provider/Transport 和 Run 状态流转图，验证 README 与实际 API 一致

## 8. Observability and Operations

- [x] 8.1 为 Run、Step、Action、Policy、Approval、Provider 和 Trigger 建立统一 Trace span 和 correlation id，验证一次任务可以串起 Agent、能力和目标服务请求
- [x] 8.2 增加平台指标：Run 成功率、Action unknown 率、审批等待时长、Provider 错误率、重复副作用率、p95 延迟和任务成本，验证 Prometheus 输出稳定
- [x] 8.3 增加连接器和 Provider 健康检查，验证单个 Provider 故障不会影响其它能力，且不会删除历史动作记录
- [x] 8.4 更新 Compose/Helm 的平台配置、Secret reference、消费者和健康探针，验证本地 Fake Service 栈可以一键启动

## 9. Integration and Release Verification

- [x] 9.1 增加平台契约测试套件，覆盖多租户隔离、Manifest、Provider 替换、Schema、错误分类和旧 ToolRegistry 兼容
- [x] 9.2 增加安全回归套件，覆盖越权读取/写入、审批前副作用、Secret 泄露、恶意响应、恶意事件和任意 URL 注入
- [x] 9.3 增加可靠性回归套件，覆盖重复 Action、超时 unknown、写后验证、版本冲突、取消、进程重启和消息重复投递
- [x] 9.4 用 Fake Service 运行端到端场景：对话查询、受控写入、审批恢复、失败恢复、事件触发和无副作用 replay，验证完整 Run/Action/Audit 链路
- [ ] 9.5 将真实沙箱服务作为独立应用变更接入，验证只需实现 Adapter 和 Manifest contract tests，不修改平台核心
- [x] 9.6 运行 `python scripts/smoke_import.py`、`python -m pytest tests -q --basetemp .\tmp\pytest-agent-platform`、前端类型检查和构建，并记录评测门禁与恢复演示结果
