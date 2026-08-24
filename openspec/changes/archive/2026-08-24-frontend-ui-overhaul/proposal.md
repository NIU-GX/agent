# frontend-ui-overhaul

## Why

前端五个页面（对话 / 能力 / 知识库 / 评测 / 用量）观感与信息架构均不达标：无暗色模式；「工作台」是侧栏底部折叠分组，入口藏得太深；对话页把一个会话建模成单条问答——发新消息即顶掉旧消息、同会话追问不新增历史条目、回答不渲染 Markdown；知识库页面走 deprecated 的 legacy 单库通道，后端原生多 KB 能力与入库流水线状态完全未接入，上传后无法查看任何处理信息。本次一次性完成设计基座与全部页面重构。

## What Changes

- **设计基座**：重构 `theme.css` 为语义化设计 token 体系；收敛各视图 scoped CSS 中散落的硬编码色值；实现三态主题（跟随系统 / 亮 / 暗）：`data-theme` 属性 + Element Plus dark css-vars + `index.html` 内联 bootstrap 防首帧闪烁 + 监听系统偏好实时切换。
- **导航重构**：「工作台」折叠分组取消，改为常驻图标导航栏（对话 / 能力 / 提示词 / 知识库 / 评测 / 用量，底部为主题切换与 Langfuse 外链）；历史会话列表从全局侧栏挪入聊天页内可收起面板。
- **对话页重写**：会话状态从「单条问答」改为多轮消息列表；引入 markdown-it + DOMPurify + 代码高亮渲染回答，支持流式增量渲染、打字光标与滚动纪律（用户上翻暂停自动滚动）；消息级操作：复制、👍👎 反馈（接已有 `/chat/feedback`）。
- **历史存储后端化（方案 B）**：新增 `chat_sessions` / `chat_messages` 表与 REST 端点（会话列表 / 消息拉取 / 改名 / 删除）；`/chat/stream` 落库用户与助手消息；前端历史面板改为读服务端，localStorage 方案废弃（不迁移旧数据）。
- **知识库页重写**：接入 KB CRUD（建库 / 改名 / 归档）与按库上传（弃用 legacy `POST /documents`）；文档详情视图展示 parse→chunk→embed→index 四阶段流水线时间轴（复用 jobs/lineage 端点）含失败原因；列表支持按库过滤与错误信息展示；聊天偏好中新增知识库多选（传 `knowledge_base_ids`）。
- **管理页翻新**：能力页统一设计语言并加搜索过滤；评测页升级为候选案例审核台（接入已有 `GET /eval/cases` / `approve` / `reject` / `GET /eval/dataset`）；用量页将 `{summary, recent}` 结构化渲染为统计卡片 + 调用记录表。

## Capabilities

### New Capabilities

- `frontend/theming`: 设计 token 体系与三态主题（跟随系统 / 亮 / 暗），含 Element Plus 变量桥接与首帧防闪烁行为要求。
- `frontend/navigation`: 全局图标导航栏与聊天页内历史面板的布局、折叠、移动端降级行为。
- `chat/history`: 服务端会话 / 消息存储、会话列表与消息 API、多轮会话的前端状态模型与历史面板交互。
- `chat/message-rendering`: 回答的 Markdown 渲染、流式增量渲染、滚动纪律与消息级操作（复制 / 反馈上报）。
- `knowledge-base/console`: 知识库管理控制台——多库管理、按库上传、文档详情流水线可视化、失败可见性、聊天选库联动。
- `admin/pages`: 能力管理页、评测候选审核台、用量页的结构化展示要求。

### Modified Capabilities

（无——`openspec/specs/` 当前为空，本变更全部为新能力。）

## Impact

- **前端**：全部 6 个视图文件 + `App.vue` + `theme.css` 重构或大改；新增依赖 `markdown-it`、`dompurify`、代码高亮库；`state/chatHistory.ts` 废弃重写为服务端 API 客户端。
- **后端 API**：纯新增端点——`GET/PATCH/DELETE /chat/sessions*`、`GET /chat/sessions/{id}/messages`、文档删除端点、`GET /documents` 列表参数扩展（kb_id 过滤、error_message 字段）。均为增量，向后兼容。
- **SSE 契约**：`/chat/stream`、`/chat/resume` 事件类型与载荷不变，仅在服务端额外落库消息；`deprecated POST /documents` 后端保留、前端停用。
- **数据库**：新增 alembic migration（chat_sessions、chat_messages 两表）。
- **权限**：沿用 X-API-Key + knowledge_base_memberships 体系，会话归属 principal 隔离。

## Non-goals

- 不迁移既有 localStorage 历史数据到服务端（开发期数据直接弃用）。
- 不做工具试运行（dry-run）、Skill 文件上传、分块内容预览（后端无对应端点，另行立项）。
- 不做 LLM 自动会话标题（先沿用首问截断）。
- 不引入 Pinia 等状态库（维持模块级 ref / composable）。
- 不做移动端专属视觉重设计（保持现有响应式断点可用即可）。
- 不改变权限模型与 ToolRegistry 门禁机制。
