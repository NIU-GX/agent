# 设计:add-eval-run-persistence

## Context

现有 `POST /eval/runs` 在 API 层组装 runner 回调并同步返回结果;无任何落库。项目已有成熟的 store 模式(`shared/eval_case_store.py`:Row 模型 + Store 类 + `_row_to_dict`)与 Alembic 迁移约定(日期前缀链)。单测以 `sqlite+aiosqlite:///:memory:` + `create_tables()` 运行。

## Goals / Non-Goals

**Goals:**
- run 级 + 逐案例明细两级持久化,支撑后续基线对比(需要逐案例配对)
- 写入路径对三种 runner 一视同仁,零业务侵入(API 层收口)

**Non-Goals:**
- 不做基线标记与对比(属 regression-gate)
- 不做数据集版本实体(run 记录数据集文件名 + 行数指纹即可)
- 不做前端视图

## Decisions

- **D1 独立 store 文件**:`shared/eval_run_store.py`,对齐 EvalCaseStore 模式。备选:塞进 db.py —— 拒绝,该文件已是多表杂烩,新能力独立成文件利于维护。
- **D2 明细用行表而非 JSON 列**:逐案例存 `eval_run_details` 行(每案例一行,分数/耗时/输入输出摘要分列)。理由:回归对比需按 case 配对查询与索引;纯 JSON 会在门禁场景退化为全量反序列化。run 级聚合指标用 JSON Text 列(结构随 kind 变化,无需关系查询)。
- **D3 配置快照由 API 层组装**:dict 含 kind/dataset/fail_under/app_env/model_route/git_sha。git_sha 取 `EVAL_GIT_SHA` 环境变量,缺省尝试 `git rev-parse --short HEAD`(子进程超时 2s,失败置 null)——避免在容器内强依赖 git。
- **D4 同步写入 + 异常吞噬**:评测本身就是秒级~分钟级任务,单次 insert 开销可忽略;写库异常 catch 后仅记日志,保证"持久化失败不阻断评测"。
- **D5 明细上限**:单次 run 明细最多存 500 行(超出截断并计数),防红队/大数据集撑爆。

## Risks / Trade-offs

- [明细行数膨胀] → D5 截断 + 列表查询只取 run 级
- [git 子进程在受限环境卡顿] → 2s 超时 + 环境变量优先
- [SQLite 单测时区] → 沿用 `_utcnow()` 与既有模式,已有先例

## Migration Plan

Alembic 迁移 `20260826_01_eval_runs.py`(revises `20260825_01`):建 `eval_runs` / `eval_run_details` 两表及索引;downgrade drop。开发环境 `ensure_schema()` 自动建表,生产走迁移。

## Open Questions

（无)
