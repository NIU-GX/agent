# 提案:前端评测工作台(eval console)

## Why

评测体系的消费入口目前只有 EvalView 的三个 tab:运行结果是临时的(刷新即丢)、数据集是单文件的行罗列(无版本/标签/锚点解析状态)、badcase 审核可用但缺状态筛选与回流统计。后端路线图(运行持久化、数据集治理、回归门禁)产出的数据需要对应的可视化工作台,否则"企业级 eval"对使用者和采购方不可见。

## What Changes

将 EvalView 升级为五个 tab 的评测工作台:

- **概览**(新增):各 kind 最近一次 run 的指标卡 + 近期趋势 sparkline、待审候选 badge、回流漏斗统计(候选→批准→入集)。
- **运行历史**(新增):持久化 run 列表(kind / 触发方式 / 数据集版本 / git sha / 时间 / 指标摘要),点击展开详情抽屉——逐案例明细、延迟与 token 花费;预留基线对比入口(regression-gate 落地后激活)。
- **运行评测**(保留现有):行为不变,run 结果自动入库并在历史中可查。
- **数据集**(升级):从行列表升级为数据集实体卡片(名称 / 版本 / 标签 regression·security·kb / 行数 / 锚点解析状态),支持触发锚点解析、按标签筛选,下钻查看案例明细(golden 锚点、query_variants、溯源)。
- **候选审核**(增强):增加 status 筛选(pending/approved/rejected)与来源统计条。

分阶段交付以解耦后端依赖:
- **A(无后端依赖,可先行)**:候选审核筛选 + 来源统计。
- **B(依赖 add-eval-run-persistence)**:概览 + 运行历史。
- **C(依赖 add-eval-dataset-governance)**:数据集实体管理。

## Capabilities

### New Capabilities
- `frontend/eval-console`: 评测工作台的信息架构与交互行为——概览指标呈现、运行历史浏览与详情、数据集实体管理与下钻、候选审核流程,以及各阶段后端能力缺席时的降级表现。

### Modified Capabilities

（无 —— `frontend/navigation` 中"评测"一级入口不变,仅页面内部重构)

## Non-goals

- 不做在线监控/漂移视图(待 add-eval-online-judge 落地后另行扩展)
- 不做人工标注增强工作台(并排对比标注等)
- 原则上不引入重型图表库:趋势用轻量 sparkline(SVG/CSS)实现,复杂图表留待设计期决策
- 不改变任何评测的后端行为

## Impact

- **API**:纯前端变更,只**消费**新增只读端点(`GET /eval/runs*`、`GET /eval/datasets`);不改任何既有 API 与 SSE 契约。
- **代码**:`frontend/src/views/EvalView.vue`(重构为多 tab 工作台或拆分组件)、`frontend/src/api/eval.ts`(新增类型与调用)、`router.ts`(路由不变)。
- **依赖**:B 阶段依赖 add-eval-run-persistence,C 阶段依赖 add-eval-dataset-governance;建议实施顺序 排在两个阶段 0 change 之后。
- **风险**:EvalView 现有交互(审核对话框、分页约定)需保持回归兼容,遵循 frontend/theming 的设计令牌。
