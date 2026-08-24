## Purpose

定义 RAG 入库与在线检索的可观测性要求：入库任务与检索请求在 Langfuse 中形成完整 trace/span 树、关键指标进入 Prometheus、失败按 error_code 可分类可告警，使"链路不清晰"变为"每一步可见可查"。

## ADDED Requirements

### Requirement: 入库链路追踪
每个入库 job SHALL 形成一条以 job 为根的追踪记录，四个阶段各为一个子 span，span 属性包含阶段统计（字符数/块数/向量数/耗时）与策略快照标识。追踪未启用时 MUST 零开销跳过，不影响流水线运行。

#### Scenario: Langfuse 关闭时入库不受影响
- **WHEN** 追踪上报处于关闭状态时上传文档并完成四阶段
- **THEN** 入库正常完成，无追踪相关错误或明显延迟开销

#### Scenario: 排查一次失败的入库
- **WHEN** 某文档 embed 阶段重试耗尽后失败
- **THEN** 通过 job 标识可在追踪系统中看到 parse/chunk 成功 span 与 embed 失败 span，失败 span 含错误分类属性

### Requirement: 在线检索追踪
每次在线检索 SHALL 作为 agent 会话 trace 下的子树上报，覆盖改写、各路召回、融合、重排等步骤，并附带诊断数据摘要；与会话 trace 的关联关系保持现有 run_id/trace_id 指针机制，不双写正文到业务库。

#### Scenario: 定位慢检索
- **WHEN** 某次问答响应缓慢
- **THEN** 在该会话的 trace 下能看到检索各步骤的耗时分布，可直接指出瓶颈阶段

### Requirement: Prometheus 指标
系统 SHALL 暴露以下指标供抓取：入库各阶段耗时直方图（按阶段与租户维度）、阶段失败计数器（按 error_code 维度）、队列深度 gauge（按队列）、检索整体延迟与各阶段延迟直方图、单次检索候选数量分布。指标命名遵循项目现有 metrics 端点的组织方式。

#### Scenario: 阶段失败率告警
- **WHEN** embed 阶段因同一 error_code 连续失败超过阈值次数
- **THEN** 从 metrics 端点可观察到该计数器持续增长，支撑外部告警规则触发

### Requirement: 错误分类与修复提示
RAG 各阶段的失败 MUST 归入有限的可识别 error_code 集合（如解析格式不支持、输入超限、维度不匹配、基础设施超时），可由调用方或运维修复的错误 SHALL 附带 hint 字段，对齐平台既有工具门禁的 `ok/error_code/hint` 约定。error_code 集合有文档维护，新增分类须同步更新。

#### Scenario: 上传不支持格式的文件被拒后的可观测痕迹
- **WHEN** 解析阶段遇到不支持的文件格式而失败
- **THEN** 该 job 的失败记录含明确的格式类 error_code 与 hint，且该错误计入对应分类的失败计数

### Requirement: SSE 检索诊断事件（向后兼容）
对话 SSE 流 SHALL 支持在 final 结果前发出可选的检索诊断事件（事件名与字段结构稳定 documented）；该事件为增量能力——既有前端与客户端不消费时行为完全不变，SSE 既有事件序列与字段不得改变。

#### Scenario: 旧版前端忽略诊断事件
- **WHEN** 未适配新事件的旧前端接收带诊断事件的 SSE 流
- **THEN** 其解析行为与升级前完全一致，final 事件内容不变

#### Scenario: 新版管理台展示诊断
- **WHEN** 前端开启检索诊断展示并收到该事件
- **THEN** 能展示本次检索的阶段耗时与召回统计
