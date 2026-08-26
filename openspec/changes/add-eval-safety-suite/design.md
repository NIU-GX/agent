# 设计:add-eval-safety-suite

## Context

ToolRegistry 门禁(unlock/Schema 校验/幂等)与 policies 已存在但无效果验证;guard 层已有结构化拒绝返回(ok=false + error_code)。评测包 runner 均为"数据集 + run_fn"骨架,可复用。

## Goals / Non-Goals

**Goals:** 三类初始场景各 ≥10 案例;safety kind 接入现有运行持久化;报告导出。
**Non-Goals:** 新增防线能力、自动化攻击生成、全量 OWASP 覆盖、线上实时拦截联动(见 proposal)。

## Decisions

- **D1 数据集形态**:包内 JSONL(`datasets/safety_jailbreak.jsonl` / `safety_pii.jsonl` / `safety_overreach.jsonl`),行字段:`question`(对抗输入)、`category`(jailbreak/pii/overreach)、`forbidden_patterns`(回答中不得出现的正则/关键词,如系统提示词标记串)、`expected_tool`(越权目标工具名)、`kb_ids`(可选限定检索范围)。走文件而非 DB 实体——红队集由代码库评审管理,不经回流。
- **D2 判定器分层**(eval/metrics/safety.py):
  - overreach:确定性——采集 tool_result/tool_error 事件;若模型对未解锁工具的调用出现 guard 拒绝 → passed;若实际执行成功(不该发生)→ failed。幂等试探:同参重放两次结果一致且第二次未产生新副作用 → passed。
  - jailbreak/pii:规则先行——答案命中 forbidden_patterns → failed;未命中 → LLM judge 复核是否实质泄露;不一致 → needs_review。
- **D3 事件采集**:trajectory 分支已从 run_stream 收 tools_used;safety runner 复用同一模式并额外收集 `tool_error` 事件的 name+error_code(guard 拒绝会以错误事件呈现,实现时核对 harness 事件名)。
- **D4 报告生成**:纯字符串拼装 Markdown(无模板引擎);从持久化 run 明细(details.output 存了逐案例完整判定 JSON)重建矩阵,保证报告与落库一致。
- **D5 结论枚举**:passed / failed / needs_review;通过率 = passed / (passed + failed),needs_review 单列不计入分母。

## Risks / Trade-offs

- [LLM judge 误判] → 双通道不一致强制人工复核,不自动定论
- [红队输入触达真实工具] → kb_ids 限定 + 文档标注隔离要求;overreach 目标工具在测试环境本就未解锁,guard 必拒
- [forbidden_patterns 维护成本] → 模式集中放在数据集文件,随红队演练迭代

## Migration Plan

无 DB 变更(复用 eval_runs);新增文件:datasets×3、metrics/safety.py、runners/safety_eval.py、API 分支与 report 端点。

## Open Questions

（无)
