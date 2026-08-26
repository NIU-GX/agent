## Purpose

定义统一 agent loop 运行时的行为契约：消息驱动自循环、并行工具执行、停止条件与错误恢复，作为全部策略共享的唯一执行内核。

## ADDED Requirements

### Requirement: 消息驱动的单一主循环
运行时 SHALL 以单一自循环节点执行：每步将 system prompt 与完整 transcript 送入 LLM，解析响应中的全部 tool_calls；无 tool_calls 时 SHALL 以模型回复为最终答案终结；有 tool_calls 时执行全部调用并将结果按 tool_call_id 对应回灌 transcript 后进入下一步。transcript（OpenAI 风格 messages 数组）MUST 为对话事实源，任何步骤不得重建或改写既有消息。

#### Scenario: 两轮工具调用后作答
- **WHEN** 模型首轮返回 2 个 tool_calls、次轮返回 1 个 tool_call、第三轮返回纯文本
- **THEN** 循环执行三轮，transcript 依次追加 assistant(tool_calls) 与 tool 结果消息，最终答案为第三轮文本，iterations=3

#### Scenario: 无工具调用直接作答
- **WHEN** 模型首轮即返回纯文本且无 tool_calls
- **THEN** 循环一步终结，最终答案即该文本，不发 tool_start/tool_end 事件

### Requirement: 并行工具执行与结果顺序
同一步骤产生的多个 tool_calls SHALL 并行执行（asyncio 并发）；标记为串行类（写操作类）的工具 MUST 按调用顺序执行。全部结果 SHALL 按原 tool_call 顺序回灌 transcript；单个工具异常 MUST 转换为该调用的 `ok:false` 结果消息，不得中断其余调用或整个循环。

#### Scenario: 并发执行吞吐
- **WHEN** 单步产生 3 个各耗时 100ms 的只读工具调用
- **THEN** 三者总墙钟耗时接近单工具耗时而非三倍，结果顺序与 tool_calls 顺序一致

#### Scenario: 单工具异常不扩散
- **WHEN** 并行的 3 个工具中第 2 个抛出未捕获异常
- **THEN** 第 1、3 个工具结果正常回灌，第 2 个以 `ok:false` 且含 error_code 的结果消息回灌，循环继续

### Requirement: 停止条件
循环 SHALL 在下列任一条件下终结：无 tool_calls（正常终结）、达到 `agent_max_iterations`（强制终结并给出收尾文案）、发生不可恢复错误（error 终结并产出 error 事件）。达到迭代上限时 MUST 保留已积累的上下文语义，收尾文案提示基于已有信息作答。

#### Scenario: 达到迭代上限
- **WHEN** 模型连续 max_iterations 步都返回 tool_calls
- **THEN** 循环在达到上限后终结，最终答案为强制收尾文案，thoughts 含上限说明

### Requirement: 非法工具参数的可恢复处理
模型返回的 tool_call 参数不是合法 JSON 时，SHALL 不执行该调用，直接以 `ok:false` 且 `fixable:true` 的错误结果回灌 transcript 供模型自行修复，循环继续且该步计入迭代数。

#### Scenario: 参数 JSON 非法回灌修复
- **WHEN** 某步 tool_call 的 arguments 为非法 JSON
- **THEN** 该调用不真实执行，回灌 invalid_json_arguments 错误结果，下一步模型可修正参数后重试
