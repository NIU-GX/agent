# 提案:在线抽样评测与漂移告警(阶段3)

## Why

badcase 回流目前是被动的(用户踩 + 重排低分触发),大量"没被踩但质量平庸"的回答无人知晓;质量劣化往往在客户投诉后才被发现。企业运营需要在流量上建立主动的质量感知:定期抽样打分、观察趋势、劣化即告警。

## What Changes

- 抽样器:定时任务从近期会话中按比例抽样(可配置采样率控制成本),携带 session_id/trace_id。
- 在线 judge:rubric 化 LLM-as-judge(经 llm-gateway 路由,计费可见),对抽样样本产出 faithfulness/relevancy/整体满意度分;judge 结果挂 Langfuse score,与 trace 关联。
- 漂移检测:滚动窗口(如 24h)均值与前一窗口比较,超阈值触发告警 webhook;低分样本自动写入 `EvalCaseStore` 候选队列(接通现有人工审核流)。
- judge 质量自校准:周期性抽取已人工审核的案例让 judge 复评,输出 judge 与人工的一致率报告,一致率低于阈值时告警。
- API:`GET /api/v1/eval/online/metrics`(窗口趋势)、告警配置读写端点。

## Capabilities

### New Capabilities
- `eval-online-judge`: 线上流量抽样、LLM-as-judge 评分、漂移检测与告警、judge 自校准的一致率要求。

### Modified Capabilities

（无 —— badcase 归集行为不变,本期只是新增一个触发源)

## Non-goals

- 不做全量流量评测(成本不可控,坚持抽样)
- 不做自动熔断/降级联动(告警后处置由人决策)
- 不做跨租户的质量排名报表(隐私边界,单租户视角即可)
- 不改变离线评测任何流程

## Impact

- **API**:新增在线指标与告警配置端点(只读+配置写),不改既有端点。不涉及 SSE。
- **代码**:定时任务挂载位置(rag-worker 或独立进程,设计期定)、`shared/eval_case_store.py`(新增 source=online_judge 的归集入口)、Langfuse score 写入。
- **DB**:抽样与窗口指标可查询 Langfuse/即时计算,如需本地趋势缓存则加一张表(设计期定)。
- **依赖**:judge 调用经 llm-gateway,需为其配置独立模型路由与预算上限。
- **前置**:建议在 add-eval-run-persistence 之后实施(评分结果需要可追溯的落点);与安全套件无强依赖,可并行。
