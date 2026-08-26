# Agent 推理策略选型

企业 Agent 平台内置四种推理策略与自动路由，按任务特征选择可在成本、延迟与质量间取得平衡。

## CoT 思维链

CoT（Chain-of-Thought）让模型在给出答案前逐步推理，一般不调用工具或仅少量调用。
适合纯文本推理、总结、改写类任务；成本最低、延迟最小。

## ReAct 推理行动循环

ReAct（Reason + Act）交替进行 Thought 与 Action，并根据 Observation 决定下一步，
是工具型任务的默认策略。企业落地必须设置 max_iterations 并检测重复工具调用，避免无限循环。

## Plan-and-Execute 规划执行

Plan-and-Execute 先生成完整计划再逐步执行，长任务与多步骤任务比 ReAct 更省 token、方向感更强。
计划本身可能失败，因此需要重规划（re-plan）机制兜底。

## Multi-Agent 多智能体

Multi-Agent 由主代理将子任务分派给拥有独立上下文的子代理（spawn_subagent），
隔离噪声并支持并行调研；适合多来源对比类任务。代价是通信开销与更高的调试复杂度。

## Auto 自动路由

Auto 按意图分类与复杂度估计自动选择策略：简单问答走 CoT，需要工具的问题走 ReAct，
复杂多步任务走 plan_execute。路由错误时允许用户手动指定策略覆盖。
