## 1. 连接器契约与安全基础

- [ ] 1.1 新增 `backend/packages/integrations` 包及 `ServiceAdapter`、`ServiceToolDefinition`、`ServiceIdentity`、`ActionResult` 协议，使用 Fake Service 完成最小类型契约测试
- [ ] 1.2 实现 `SecretProvider` 抽象和首期环境变量/本地 Secret reference 实现，验证凭证不会出现在 Agent transcript、SSE、Langfuse metadata 或普通日志
- [ ] 1.3 实现统一敏感字段脱敏与服务错误分类，使用包含 Authorization、Cookie、Token 的模拟响应验证脱敏结果
- [ ] 1.4 确认首个真实 B 端服务、沙箱地址、认证方式和四个首期操作（至少两个读取、两个写入），输出适配器接口映射表和风险清单

## 2. 连接、工具与动作数据模型

- [ ] 2.1 新增服务连接、服务工具、租户身份映射、策略版本、服务事件、动作、审批和动作审计的 SQLAlchemy 模型，验证所有租户查询都有索引和租户条件
- [ ] 2.2 新增 Alembic 迁移及 `ensure_schema` 注册，验证空数据库建表、旧数据库升级和 downgrade 不影响现有表
- [ ] 2.3 实现连接/工具/策略/动作/事件/审计 Store，验证租户隔离、状态转换约束、幂等唯一约束和分页查询
- [ ] 2.4 实现 Fake Service 状态存储，支持版本冲突、超时、重复请求和写后查询，验证其行为可被集成测试控制

## 3. 企业服务适配器

- [ ] 3.1 实现通用 `ServiceClient`，集中处理 Secret 注入、请求超时、响应大小、HTTP 状态分类、连接池和服务端 request id，验证成功/4xx/5xx/超时映射
- [ ] 3.2 实现 Fake Service Adapter 的查询和写入工具，并通过 `ToolRegistry` 注册稳定的业务工具名，验证模型只能看到业务 Schema 而不能传入 URL、Header 或租户凭证
- [ ] 3.3 实现首个真实 B 端服务 Adapter，覆盖已确认的读取和写入操作，验证 Adapter contract tests 与 Fake Service 测试套件均通过
- [ ] 3.4 接入服务连接健康检查和状态缓存，验证健康失败只影响当前连接、记录分类错误，并且管理 API 能返回最近检查时间和延迟
- [ ] 3.5 为连接器增加启停、工具白名单和服务范围校验，验证禁用连接后不会创建外部服务请求

## 4. 受控动作执行与审批

- [ ] 4.1 实现租户/主体/服务/操作/资源维度的 Action Policy Resolver，验证 allow、ask、deny 和未匹配写操作的默认策略
- [ ] 4.2 将动作状态机接入 Agent harness，支持 planned、awaiting_approval、approved、executing、verifying、succeeded、failed、unknown，验证非法状态转换被拒绝
- [ ] 4.3 为写操作生成稳定幂等键并落库加唯一约束，验证同一 run/step 重复调用只产生一次外部副作用并返回首次结果
- [ ] 4.4 实现审批持久化和现有 `interrupt`/`/chat/resume` 接线，验证审批前不产生副作用、拒绝后动作不执行、批准后可继续同一 checkpoint
- [ ] 4.5 实现超时后的 unknown → verifying 流程，验证已完成写入不会重复执行、未完成写入只在策略允许时有限重试
- [ ] 4.6 实现写后验证和资源版本冲突处理，验证验证失败时 Agent 不得返回“已完成”，版本变化时要求重新读取
- [ ] 4.7 将服务凭证和敏感响应从工具结果、事件、Trace 和审计记录中移除，验证敏感字段回归测试覆盖正常响应和异常响应
- [ ] 4.8 将动作成本、耗时、步骤和错误分类接入现有 run tracking，验证动作审计能关联 run_id、trace_id、策略版本和幂等键

## 5. 管理与查询 API

- [ ] 5.1 新增连接管理 API（列表、创建、更新、禁用、健康检查），验证管理员权限、租户隔离和 Secret reference 脱敏
- [ ] 5.2 新增服务工具和策略 API（列表、风险级别、权限、白名单、allow/ask/deny 版本更新），验证策略更新只影响后续动作
- [ ] 5.3 新增动作状态和审计查询 API，验证按租户、服务、run、主体和状态过滤，并拒绝跨租户查询
- [ ] 5.4 扩展现有 SSE 事件以表达服务动作等待审批和状态更新，验证旧前端忽略新增事件时现有对话流程仍可完成

## 6. 事件驱动 Agent Run

- [ ] 6.1 新增服务事件接收 API，实现 HMAC/时间窗口/租户映射校验，验证非法签名、过期事件和未注册服务不会创建 Run
- [ ] 6.2 实现 `tenant_id + service + event_id` 去重和事件持久化，验证重复投递最多创建一个 Agent Run 并返回已有运行标识
- [ ] 6.3 复用 RabbitMQ 投递事件任务，新增受限 Agent Run 消费逻辑，验证 HTTP 接口不等待长任务且状态可查询
- [ ] 6.4 为事件订阅接入 Agent、工具白名单、资源范围和预算限制，验证事件正文不能解锁未授权工具或修改策略
- [ ] 6.5 验证消费者重启和重复投递场景下，已确认成功的动作不会重复执行，未完成动作可从 checkpoint/动作状态恢复

## 7. 前端与可观测性

- [ ] 7.1 新增服务连接管理视图，展示服务、租户、健康状态、工具数量和脱敏凭证引用，验证非管理员和跨租户数据不可见
- [ ] 7.2 在能力管理页展示服务工具风险、所需权限、策略版本和启用状态，验证修改为 ask 后前端显示待审批状态
- [ ] 7.3 新增动作审计视图，展示计划、审批、执行、验证、失败原因、耗时、成本和 Trace 链接，验证 Token 等敏感字段不渲染
- [ ] 7.4 为连接请求、审批、动作执行、验证和事件消费增加 Langfuse span/Prometheus 指标，验证 Trace 能串联 Agent Run 与外部 request id
- [ ] 7.5 更新 `docs/architecture.md`、README 和 Compose/Helm 配置，修正文档中的旧 SSE 事件类型并补充服务控制数据流和部署变量

## 8. 质量门禁与发布验证

- [ ] 8.1 增加连接器 contract tests，覆盖 Schema 校验、租户隔离、凭证注入、健康检查和错误分类，验证 `pytest` 全部通过
- [ ] 8.2 增加动作安全测试，覆盖越权写入、审批前副作用、拒绝、重复调用、并发版本冲突和敏感信息泄露，验证失败用例均被阻断
- [ ] 8.3 增加恢复集成测试，模拟外部服务超时、RabbitMQ 重复消息和 Agent 进程重启，验证动作最终状态正确且副作用至多一次
- [ ] 8.4 增加企业服务场景评测数据集，评测任务成功率、状态变更正确率、未授权动作率、重复副作用率、p95 延迟和单任务成本
- [ ] 8.5 将真实沙箱评测接入现有 eval/regression gate，验证工具、Prompt、连接器或策略变更出现退化时阻止发布
- [ ] 8.6 运行 `python scripts/smoke_import.py`、`python -m pytest tests -q --basetemp .\tmp\pytest-service-control`、前端类型检查和构建，并记录 Fake Service 与真实沙箱验收结果
