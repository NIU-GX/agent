## Purpose

定义 harness 上下文管理契约：token 预算估算、超限压缩（compaction）行为与压缩后的语义保证，确保长会话不撞模型上下文窗口且关键信息可见可观测。

## ADDED Requirements

### Requirement: token 预算估算
上下文管理器 SHALL 在每步 LLM 调用前估算 system + transcript 的 token 占用；估算方式 MUST 无重型依赖（启发式），且估算阈值与保留条数可经 settings 配置。预算内时 MUST 零额外 LLM 调用、零消息变更。

#### Scenario: 预算内零开销
- **WHEN** 估算占用低于 `context_budget × compact_threshold`
- **THEN** transcript 原样送入 LLM，不触发压缩、不产生额外调用与事件

### Requirement: 超限自动压缩
估算超限时 SHALL 执行压缩：保留 system 与最近 `keep_recent`（默认 6）条消息，将其余消息经一次 LLM 调用摘要为单条带 compacted 标记的消息置于保留段之前；压缩后仍超预算时 SHALL 以砍半保留段方式重试（不递归摘要摘要），直至满足预算或保留段仅剩 system 与最近 1 条。压缩 MUST NOT 改动保留段消息的原文。

#### Scenario: 长会话压缩到预算内
- **WHEN** 20 条长消息的会话估算超限
- **THEN** 压缩后 transcript = system + 1 条 compacted 摘要 + 最近 6 条原文，估算满足预算，最近 6 条逐字保留

#### Scenario: 摘要后仍超预算
- **WHEN** 单条保留消息即接近预算
- **THEN** 保留段收缩至最近 1 条且仍给出满足预算的可执行上下文，不抛错

### Requirement: 压缩可观测
每次压缩 SHALL 发出 `context_compacted` 事件（载荷含压缩前后估算 token 数与被压缩消息数），并在运行登记中累加压缩次数。事件 MUST 在压缩发生的步骤内产出。

#### Scenario: 压缩事件载荷
- **WHEN** 某步触发一次压缩
- **THEN** SSE 流中先于该步 message_delta 事件出现 `context_compacted`，载荷含 before/after/dropped_messages 三个字段且 after < before
