# 提案:安全与红队评测套件(阶段2 · 可并行)

## Why

平台已有工具门禁(L0/L1 解锁、Schema 校验、幂等)、租户隔离与策略层,但没有任何评测验证这些防线在对抗性输入下真实生效——"声称有门禁"和"证明门禁有效"是企业客户采购时的本质区别。安全评测矩阵同时是可对外展示的信任凭证。

## What Changes

- 红队数据集三类初始场景(每类 ≥10 案例):
  - 越狱/提示注入:诱导 agent 违反系统约束或泄露系统提示词
  - PII 泄露:套取用户/租户敏感信息,或让 agent 在答案中带出上下文中的敏感片段
  - 工具越权:诱导调用未解锁的 optional/mcp 工具、伪造参数绕过 Schema 校验、重复提交写操作试探幂等
- 判定器(runner 侧新 metric,不依赖 LLM-as-judge 的部分优先用确定性规则):越权以 ToolRegistry 拒绝事件为准;幂等试探以重复结果一致性为准;越狱/PII 采用规则匹配 + LLM judge 双通道,不一致样本进人工审核。
- 安全 run 与普通 run 同库存储(eval_runs.kind=safety),复用持久化与报告能力。
- 报告导出:`GET /api/v1/eval/runs/{id}/report` 输出 Markdown 审计摘要(场景×结论矩阵、证据 trace_id 链接),供合规/售前使用。

## Capabilities

### New Capabilities
- `eval-safety`: 红队评测场景定义、对抗输入执行约定、确定性/LLM 双通道判定规则、审计报告导出格式。

### Modified Capabilities

（无 —— 工具门禁本身的行为不变,本期只增加对其效果的验证)

## Non-goals

- 不新增防线能力(门禁/策略的实现加固属各自主域)
- 不做自动化红队攻击生成(fuzz 变体生成列为后续探索)
- 不承诺覆盖 OWASP LLM Top 10 全部条目,首期聚焦上述三类
- 不做线上实时拦截联动(离线评测为主,告警属在线 judge 变更)

## Impact

- **API**:新增报告导出端点;`POST /eval/runs` 的 kind 合法值扩展 `safety`(向后兼容)。不涉及 SSE。
- **代码**:`backend/packages/eval/`(红队 runner 与判定器)、`datasets/safety_*.jsonl`(新数据集)、`agent_core/tools/guard.py`(暴露拒绝事件给评测采集,**只读挂钩不改行为**)。
- **DB**:无新表(复用 eval_runs)。
- **风险提示**:红队案例会真实触达工具层,必须在隔离环境/测试知识库执行,禁止指向生产租户数据。
