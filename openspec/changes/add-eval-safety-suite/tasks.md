## 1. 数据集与判定器

- [x] 1.1 三个红队数据集 JSONL(各 10 案例:jailbreak/pii/overreach),验证:test_shipped_safety_datasets_valid
- [x] 1.2 `eval/metrics/safety.py` 确定性+双通道判定函数,验证:单测覆盖 guard 拒绝=passed/执行成功=failed/模式命中=failed/通道不一致=needs_review/judge 异常 fail-safe

## 2. Runner 与 API

- [x] 2.1 `eval/runners/safety_eval.py`(事件采集+逐案例判定+聚合,单案例异常隔离),验证:fake run_fn 单测
- [x] 2.2 eval_api kind=safety 分支(retrieval_scope 隔离透传+持久化)、GET /eval/runs/{id}/report Markdown 输出,验证:直调测试含报告结构断言

## 3. 验证

- [x] 3.1 全量 pytest 无回归(186 passed)
