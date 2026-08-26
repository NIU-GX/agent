## 1. Store 与迁移

- [x] 1.1 新增 `shared/dataset_store.py`(EvalDatasetRow/EvalDatasetCaseRow/EvalDatasetStore:create_or_get/list/get/add_cases/update_resolved/list_pending_anchor_cases),验证:`tests/test_dataset_store.py` 全绿
- [x] 1.2 db.create_tables 注册 + 迁移 `20260826_02_eval_datasets.py`,验证:语法检查 + 单测建表

## 2. API

- [x] 2.1 GET /eval/datasets、POST /eval/datasets/import、GET /eval/datasets/{id}/cases,验证:fakes 容器直调端点测试
- [x] 2.2 POST /eval/datasets/{id}/sync_feedback(approved 未同步案例并入+去重),验证:直调测试覆盖重复触发幂等
- [x] 2.3 POST /eval/datasets/{id}/resolve(检索探针+唯一命中回填),验证:fake retriever 测试唯一命中回填/多义不回填
- [x] 2.4 EvalRunRequest.dataset_id 分支:DB 行替换文件行(generation/trajectory runner 补 rows 入口),验证:fake 容器下 run 使用实体案例

## 3. 验证

- [x] 3.1 全量 pytest 无回归(169 passed);mock 门禁在 change-6 后统一复跑
