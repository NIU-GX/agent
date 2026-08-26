## MODIFIED Requirements

### Requirement: 流式增量渲染
流式生成期间，已到达的部分回答 SHALL 以增量 Markdown 形式实时呈现（而非等待完成后一次性渲染），并有明确的生成中指示；生成完成后以 `run_finished` 的 answer 为准。

#### Scenario: 生成过程可见
- **WHEN** 回答正在流式生成（message_delta 事件持续到达）
- **THEN** 界面持续增长地显示已生成部分的渲染结果，并存在进行中指示（如光标）

#### Scenario: 完成态以终值为准
- **WHEN** run_finished 事件到达
- **THEN** 该轮回答以 run_finished.answer 整体替换渲染，生成中指示消失

### Requirement: 过程与错误可见性
工具调用、思考步骤、引用等执行过程 SHALL 保持可折叠查看：过程条目按 v2 事件流呈现（thought / plan / tool_call+tool_result 按 call_id 配对 / agent_started+agent_finished / context_compacted）；`run_failed` 事件 SHALL 以醒目样式呈现且不得静默吞掉。Langfuse 追踪入口 SHALL 保留。

#### Scenario: 过程折叠展开
- **WHEN** 一次包含工具调用的对话结束后用户点击「查看过程」
- **THEN** 按时间序展示路由、策略、工具调用等步骤，每个工具条目含名称、参数与成败状态

#### Scenario: 错误不被吞掉
- **WHEN** SSE 流推送 run_failed 事件
- **THEN** 界面出现明显的错误提示内容

#### Scenario: 压缩过程可见
- **WHEN** 运行中发生上下文压缩（context_compacted 事件）
- **THEN** 过程区出现压缩条目（含压缩前后 token 估算），不影响回答内容渲染
