## 1. 存储与对比核心

- [x] 1.1 迁移 `20260826_03_eval_run_baseline.py`(is_baseline 列+索引)+ EvalRunStore.set_baseline/get_baseline,验证:单测覆盖取代语义
- [x] 1.2 `eval/comparison.py`:compare_runs 纯函数(方向表/容差/配对/verdict),验证:单测覆盖回归/放行/不可比/avg_steps 反向

## 2. API 与脚本

- [x] 2.1 POST /eval/runs/{id}/baseline、GET /eval/runs/baseline?kind=、GET /eval/runs/compare,验证:fake store 直调测试
- [x] 2.2 live gate 脚本 --baseline 模式(auto/run_id/off),验证:verdict→exit 映射逻辑内联于脚本;端点侧由 2.1 测试覆盖
- [x] 2.3 CI 增加 eval-live-gate 可选 job(vars 门控),验证:yaml 结构审查通过

## 3. 验证

- [ ] 3.1 全量 pytest 无回归(与 change-4 完成后统一执行)
