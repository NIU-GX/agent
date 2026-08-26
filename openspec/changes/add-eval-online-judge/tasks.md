## 1. 存储与服务核心

- [ ] 1.1 配置项(eval_online_* / eval_alert_webhook_url)+ 迁移 `20260826_04_eval_online_scores.py`,验证:语法检查+建表单测
- [ ] 1.2 `shared/online_eval.py`:抽样配对/rubric 打分/落库去重/漂移检测/webhook 告警,验证:`tests/test_online_eval.py` 覆盖去重、解析失败跳过、漂移判定、低分回流

## 2. API 与挂载

- [ ] 2.1 GET /eval/online/metrics、POST /eval/online/run、POST /eval/online/calibrate(复用 leak/safe 探针),验证:fake 容器直调测试
- [ ] 2.2 AppState 注入 + lifespan 后台循环(默认关、aclose 取消),验证:导入无错+开关关闭时不建任务

## 3. 验证

- [ ] 3.1 全量 pytest 无回归
