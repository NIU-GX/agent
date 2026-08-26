## 1. Store 与迁移

- [x] 1.1 新增 `shared/eval_run_store.py`(EvalRunRow/EvalRunDetailRow/EvalRunStore:create/get/list),验证:`tests/test_eval_run_store.py` 全绿
- [x] 1.2 `db.create_tables()` 注册新模块;新增迁移 `20260826_01_eval_runs.py`,验证:`python -c` 导入迁移链无错 + 单测建表通过

## 2. API 接线

- [x] 2.1 deps.py AppState 增加 `eval_runs` 字段并在容器装配,验证:导入 app.main 无错
- [x] 2.2 eval_api 三种 kind 结果统一持久化并在响应追加 `run_id`;新增 GET /eval/runs 与 GET /eval/runs/{id},验证:pytest 新增 API 测试

## 3. 验证

- [x] 3.1 全量 pytest 无回归(最终 193 passed);mock eval 门禁 exit=0
