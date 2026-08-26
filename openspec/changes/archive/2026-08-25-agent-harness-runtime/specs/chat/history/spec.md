## MODIFIED Requirements

### Requirement: 多轮会话的前端状态模型
对话页 SHALL 以有序消息列表为渲染模型：发送新消息时旧消息 MUST 保持在视图中，本轮回答以追加方式呈现；「新对话」操作 SHALL 清空视图进入空白会话态，且不影响任何既有会话数据。事件归约 SHALL 消费 harness v2 事件集：`run_started` 建立本轮、`message_delta` 追加回答内容、`tool_call`/`tool_result` 按 `call_id` 配对生成过程条目、`run_finished`/`run_failed` 写终态、`hitl_required` 进入中断确认态、`context_compacted` 计入过程信息。

#### Scenario: 追问时旧内容不消失
- **WHEN** 用户在已有回答下方输入第二个问题并发送
- **THEN** 第一轮的问题与回答仍完整可见，第二轮问答追加在其后

#### Scenario: 新对话进入空白态
- **WHEN** 用户点击「新对话」按钮
- **THEN** 视图清空为欢迎态，历史面板中既有会话条目数量不变

#### Scenario: 并行工具过程配对
- **WHEN** 一轮运行中 3 个工具并行执行，tool_call/tool_result 事件交错到达
- **THEN** 归约后过程区呈现 3 条各自完整的工具条目，每条的成败与对应 call_id 一致，不出现孤儿或错配

#### Scenario: 运行终态落地
- **WHEN** SSE 流以 run_finished（或 run_failed）结束
- **THEN** 该轮回答标记完成（或失败态可见），生成中指示消失，反馈操作可用
