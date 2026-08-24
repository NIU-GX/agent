# frontend-ui-overhaul — 设计文档

## Context

前端为 Vue 3 SFC + 模块级 ref 状态（无 Pinia）+ Element Plus 全量引入 + 自绘混合；`theme.css` 仅有一套亮色 `:root` 变量，各视图 scoped CSS 散落硬编码色值。对话页状态模型是单条问答（`lastQuestion` + `answer` 两个 ref），历史存 localStorage（每会话仅存最后一问一答）。后端 `run_store` 只落 session→run 指针无消息体；LangGraph Postgres checkpointer 存 thread 状态但属内部实现，不适合当读取 API。知识库侧后端多 KB（`document_versions.kb_id`、KB CRUD、按库上传）、入库阶段表（`ingest_stage_runs`，jobs/lineage 端点可查状态与错误）均已就绪，前端只用了 legacy 三端点。

约束：前端只经 `/api/v1` 通信；SSE 事件契约不变；文档与注释中文；conventional commits。

## Goals / Non-Goals

**Goals:**

- 单一 token 体系同时支撑亮 / 暗 / 跟随系统三态，全界面无漏色残块
- 会话历史服务端化，多轮消息完整可见
- 各页面信息架构达到可用且观感统一

**Non-Goals:** 见 proposal（不迁移旧 localStorage 数据、不做 dry-run / Skill 上传 / 分块预览、不做 LLM 标题、不引 Pinia、不做移动端专属视觉、不改权限模型）。

## Decisions

### D1. 三态主题实现：`data-theme` 属性 + Element Plus `html.dark` 双写

- 存储：localStorage `agent.theme` = `system | light | dark`（单一事实源）。
- 应用：根元素写 `data-theme="light|dark"`（有效值），同时同步 EP 官方暗色的 `html.dark` class 并引入 `element-plus/theme-chalk/dark/css-vars.css`。
- system 态解析：CSS 端用 `@media (prefers-color-scheme: dark)` 下 `:root:not([data-theme="light"])` 兜底；JS 端监听 `matchMedia('(prefers-color-scheme: dark)').change` 实时改写 `data-theme`。
- 防闪烁：`index.html` `<head>` 内联同步 bootstrap 脚本（读存储 → 定 effective 值 → 设属性），try/catch 包裹防隐私模式。
- 备选否决：cookie + SSR（纯 SPA 无服务端渲染，不值得）；布尔开关（丢失 follow-system，用户明确要求跟随系统）。

### D2. Token 架构：语义层单点定义

`theme.css` 重构为语义 token（表面 / 墨色 / 线条 / 强调 / 状态色 / 字体 / 圆角 / 阴影），`:root` 放亮色取值，`[data-theme="dark"]` 放暗色取值；EP 组件变量在两套取值内各自桥接（现有 `.el-*` 覆盖迁入）。视图 scoped CSS 中所有硬编码色替换为 `var(--…)`——这是本次最大的机械工作量，按视图逐个清理并在 tasks 中独立验证。

### D3. Markdown 渲染：markdown-it + DOMPurify + highlight.js

- **markdown-it**（胜出 marked：生态与配置面更稳；胜出 unified/mdast：体积与接入成本低）。流式期间对当前累积文本整段重解析，本量级性能足够。
- **DOMPurify** 渲染后强制消毒；markdown-it 关闭 `html: true`，双保险。
- **highlight.js**（胜出 Shiki：同步高亮适配流式、体积小）；流式进行中不高亮，final 后统一高亮一次，规避反复重高亮开销；代码块复制按钮在渲染钩子中注入。
- 数学公式（KaTeX）不在本期。

### D4. 会话存储 schema 与落库时机

```
chat_sessions: id(uuid pk) tenant_id principal_id title created_at updated_at
               index(tenant_id, updated_at)
chat_messages: id(uuid pk) session_id(fk) role(user|assistant) content text
               run_id? trace_id? created_at    index(session_id, created_at)
```

- 落库时机：`/chat/stream` 开始（确定 session_id 后）写 user 消息；`final` 事件到达后异步写 assistant 完整回答（`asyncio.create_task`，不阻塞事件转发）。中途失败只保留 user 消息，UI 对该轮显示「生成中断」态。
- HITL resume 的最终回答同样在 final 落库。
- 标题 = 首问截断（复用现 `titleFor` 规则），PATCH 可改名。
- 备选否决：从 LangGraph checkpoint 反推消息——格式耦合内部 state、跨策略不一致、无稳定读取 API。

### D5. 新增后端端点（全部增量）

| 端点 | 说明 |
|---|---|
| `GET /chat/sessions` | 会话列表（倒序分页，principal/租户隔离） |
| `GET /chat/sessions/{id}/messages` | 全量消息 |
| `PATCH /chat/sessions/{id}` | 改名 |
| `DELETE /chat/sessions/{id}` | 删会话级联删消息 |
| `DELETE /documents/{version_id}` | 文档删除：version.status→tombstoned + 取消 active（复用既有枚举，不物理删向量数据） |

`GET /documents` 扩展：`kb_id` 过滤参数；返回体增加 `error_message`、`job_id`（`list_documents_for_scope` SQL 补列）。评测审核台零后端改动（cases/approve/reject/dataset 现成）。

新文件落位：会话 store 放 `shared`（如 `shared/chat_store.py`），路由挂 `api/v1/chat.py` / `documents.py`，alembic migration 一个（两表）。

### D6. 导航布局

桌面：左侧常驻 rail（展开 ≈220px 图标+文字 / 折叠 ≈64px 仅图标+tooltip），六入口等权重排布；底部主题切换、Langfuse 外链、折叠钮。历史面板移入 ChatView 内部（≈260px，可收起，状态记忆于 localStorage）。移动端（≤860px 断点）：rail 转顶部横条，历史面板转覆盖抽屉。`keep-alive` 保留（ChatView 现有语音录制等状态依赖它）。

### D7. 前端状态组织

新增 composable：`useConversation`（消息数组、发送 / 恢复 / 流式事件归约）、`useSessions`（列表拉取 / 缓存失效）、`useTheme`（三态读写与系统监听）。`state/chatHistory.ts` 删除；localStorage 仅存「最近活跃 sessionId」用于刷新恢复 + 主题 + 侧栏偏好。路由 query `?session=` 机制保留作为深链入口。

### D8. 组件库策略

表格类管理界面统一用 el-table / el-form（DocsView 已验证可行），聊天区维持自绘（EP 无合适对话组件）；设计语言靠 D2 token 层统一，不再出现原生 input 加自定义 class 的混搭。

## Risks / Trade-offs

- [一次性重构回归面大] → 提交顺序固定为 基座 → 导航 → 聊天页 → 知识库 → 管理页，每个 capability 合入前 `vue-tsc && vite build` 通过 + 手测清单过一遍；tasks 按此粒度拆分
- [assistant 消息 final 才落库，进程崩溃丢最后回答] → 接受：user 消息必在，损失可容忍；后续可加流式增量落库
- [markdown XSS] → DOMPurify + 关闭 raw HTML，双保险；以注入用例做验证任务
- [hljs 高亮长代码块卡顿] → 流式中不高亮、final 后一次高亮；超长代码块截断高亮行数
- [`awaiting_review` 为裸字符串不在枚举内] → 前端按字符串匹配处理并注释说明，本次不改后端枚举（避免连带 worker 改动扩大化）
- [旧 localStorage 历史与新 UI 并存造成困惑] → 直接停用旧 key，读不到即空态（Non-goal 已声明不迁移）
- [多 KB 上传高级参数吓到普通用户] → 高级选项默认折叠，默认值走系统配置

## Migration Plan

1. alembic migration 先行（纯增表，旧代码不受影响）
2. 后端新端点部署（向后兼容，旧前端照常工作）
3. 前端按 capability 顺序合并（基座最先）
4. 回滚：前端回退镜像即可；deprecated `POST /documents` 端点保留未删，可随时切回

## Open Questions

- 会话列表是否需要标题搜索？当前判定不需要（量级小、有浏览器查找兜底），后续有需求再加。
