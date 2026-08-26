# 设计:add-eval-online-judge

## Context

badcase 归集目前是被动触发(踩/低分);Langfuse 已有全量 trace 但无结构化质量分。llm-gateway 可为 judge 提供统一出口与计费观测。安全套件已沉淀可复用的 judge 通道(`llm_leak_verdict`)。

## Goals / Non-Goals

**Goals:** 抽样→打分→落库→漂移→告警→回流的最小闭环;一致性校准机制。
**Non-Goals:** 全量流量评测、自动熔断联动、跨租户报表、离线流程改动(见 proposal)。

## Decisions

- **D1 服务位置**:纯逻辑放 `shared/online_eval.py`(OnlineJudgeService,依赖注入 db/llm/case_store,单测友好);调度循环挂 API 进程 lifespan(asyncio task),由 `eval_online_enabled`(默认 False)门控——rag-worker 保持零改动;多副本部署时循环会并行运行,抽样去重以 message_id 唯一约束兜底。
- **D2 抽样实现**:直接查询 ChatMessageRow 最近 assistant 消息并在 Python 内配对同一会话中最近的前置 user 消息;按 sample_size 截取。备选(跨表 join SQL)被拒——消息量小,内存配对更可读。
- **D3 评分落库**:新表 `eval_online_scores`(message_id 唯一索引防重复;session_id/trace_id 关联;score_relevancy 0~1、score_overall 1~5)。趋势缓存即本表,无需额外聚合表。
- **D4 rubric 协议**:judge 提示词要求输出严格 JSON `{"relevancy": 0~1, "overall": 1~5}`;解析失败该样本跳过(计数 reported)。容错优先于强一致。
- **D5 漂移方向**:两指标均高优;prev-current > threshold 判漂移;threshold 默认 0.1(relevancy)/0.5(overall)按指标尺度分别设默认,允许配置全局覆盖……简化:v1 用单一配置阈值作用于归一化后的 relevancy 与 overall/5。告警经 httpx POST JSON(webhook URL 未配置则仅记日志)。
- **D6 校准通道**:复用安全套件 `llm_leak_verdict`(leak/safe 二分类)作为 judge 一致性探针——人工标注样本来自未来标注工作台导出,v1 经请求体直传。理由:leak/safe 有明确 ground truth 语义,比开放打分更可校准。

## Risks / Trade-offs

- [judge 成本] → 抽样量配置化 + 走网关计费观测;默认关闭
- [多副本重复评测] → message_id 唯一约束幂等
- [LLM 输出非 JSON] → 解析失败跳过并计数,不影响批次

## Migration Plan

迁移 `20260826_04_eval_online_scores.py`;无破坏性变更,开关默认关。

## Open Questions

（无)
