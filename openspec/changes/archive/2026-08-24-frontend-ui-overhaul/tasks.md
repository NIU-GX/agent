# frontend-ui-overhaul — 任务清单

> 提交顺序即依赖顺序：基座 → 后端 → 导航 → 聊天 → 知识库 → 管理页 → 回归。

## 1. 设计基座（frontend/theming）

- [x] 1.1 重构 `theme.css` 为语义 token 体系：`:root` 亮色取值 + `[data-theme="dark"]` 暗色取值，引入 `element-plus/theme-chalk/dark/css-vars.css` 并把现有 `.el-*` 覆盖迁入两套取值。验证：构建通过；手动在根元素切换 `data-theme` 全站换肤无残块。
- [x] 1.2 `index.html` `<head>` 加内联 bootstrap 脚本（读 `agent.theme` → 定有效值 → 设属性，try/catch 包裹）；新增 `useTheme` composable（三态读写持久化 + `matchMedia` change 监听）。验证：dark 偏好刷新无闪白；system 态下切换 OS 外观实时跟随。
- [x] 1.3 清理全部视图 scoped CSS 硬编码色为 token：`App.vue`、`ChatView.vue`、`CapabilitiesView.vue`、`PromptsView.vue`、`EvalView.vue`、`UsageView.vue`、`DocsView.vue`。验证：`grep -E "#[0-9a-fA-F]{3,8}|rgba?\(" views/ App.vue` 仅剩 token 文件命中；双主题遍历六页无漏白/死黑区域。
- [x] 1.4 导航栏底部主题切换控件（三态循环、当前态可视）。验证：循环切换生效、刷新后保持。

## 2. 会话存储后端（chat/history）

- [x] 2.1 新增 alembic migration 建 `chat_sessions` / `chat_messages` 两表（含 `(tenant_id, updated_at)`、`(session_id, created_at)` 索引）+ `shared/chat_store.py`（create/upsert/list/messages/rename/delete）。验证：`alembic upgrade head` 成功；pytest 覆盖 store CRUD。
- [x] 2.2 `/chat/stream` 与 `/chat/resume` 接入落库：user 消息开始时写、assistant 消息 final 时经 `asyncio.create_task` 异步写；流失败仅保留 user 消息。验证：pytest 模拟成功/中断两条路径后查表断言。
- [x] 2.3 会话 REST 端点：`GET /chat/sessions`（倒序分页）、`GET /chat/sessions/{id}/messages`、`PATCH /chat/sessions/{id}`、`DELETE /chat/sessions/{id}`（级联删消息），principal + 租户隔离。验证：pytest 覆盖跨租户不可见、删除级联；curl 手测。
- [x] 2.4 `GET /documents` 扩展：`kb_id` 过滤参数、返回体增加 `error_message` / `job_id`。验证：pytest 断言新字段；构造一个入库失败的文档确认列表带出错误摘要。

## 3. 导航重构（frontend/navigation）

- [x] 3.1 `App.vue` 改常驻 rail：六入口等权重 + 底部主题切换 / Langfuse 外链 / 折叠钮（折叠态 tooltip 可辨、状态持久化），移除「工作台」分组。验证：任一页面一跳直达六个页面；当前路由高亮；折叠记忆。
- [x] 3.2 窄屏降级：≤860px 时 rail 转顶部横条，历史面板转覆盖抽屉。验证：窄视口下六页可达、历史可开合、新对话可发起。

## 4. 聊天页重写（chat/history + chat/message-rendering）

- [x] 4.1 Markdown 渲染管线：markdown-it（关闭 raw html）+ DOMPurify 消毒 + highlight.js（流式中不高亮、final 后统一高亮）+ 代码块复制按钮。验证：标题/列表/表格/代码块渲染用例清单通过；`<script>`/`onclick` 注入片段不执行。
- [x] 4.2 `useConversation` 多轮状态模型：有序消息数组替代 `lastQuestion`/`answer` 单槽位，SSE 事件按角色归约追加；打字光标指示；滚动纪律（上翻暂停、近底恢复）；生成中断的 user 消息保留并显示中断态。验证：同会话连续三轮问答旧内容全程可见；生成中上翻不被拽回。
- [x] 4.3 历史面板服务端化：`useSessions`（列表拉取/失效重取）+ 点击恢复全量消息 + 改名/删除 + `?session=` 深链 + 刷新恢复（localStorage 仅存最近活跃 sessionId）；删除 `state/chatHistory.ts` 及旧 key。验证：新对话发送后面板首位出现且仅一条；追问不新增条目；清除站点数据后历史仍在；深链直开对应会话。
- [x] 4.4 消息操作：复制整条回答（纯文本）；👍👎 反馈控件，负反馈调 `POST /chat/feedback` 带 session/run/trace 标识。验证：剪贴板内容正确；负反馈后接口返回 recorded 且评测侧候选出现。
- [x] 4.5 过程与错误可见性迁移：activity 折叠列表、error 事件醒目样式、Langfuse 追踪链接保留。验证：含工具调用的对话可展开过程；构造 error 流界面有明确报错。

## 5. 知识库控制台（knowledge-base/console）

- [x] 5.1 库列表与切换器 + admin CRUD（建库 / 改名 / 归档），非授权者隐藏管理入口。验证：admin 与受限 membership 两个 API Key 分别手测可见范围与操作权限。
- [x] 5.2 按库上传：走 `POST /knowledge-bases/{kb_id}/documents`，解析/分块高级参数默认折叠；前端停用 legacy `POST /documents`。验证：上传后文档归属所选库（API/DB 确认），legacy 通道零调用。
- [x] 5.3 文档详情流水线时间轴：lineage/jobs 数据映射 parse→chunk→embed→index 四阶段状态/attempt/耗时，失败行展示 error_code/error_message；`awaiting_review` 显示发布按钮。验证：一份正常入库与一份人为失败文档分别满足 spec 场景。
- [x] 5.4 列表改造（按库过滤、状态徽章、chunk_count、时间、失败行错误摘要）+ 新增 `DELETE /documents/{version_id}` 端点（tombstone 语义）与前端二次确认删除。验证：删除后列表消失且检索不再命中该文档内容。
- [x] 5.5 聊天偏好知识库多选：选中集合传 `knowledge_base_ids`，缺省不传由后端取全部可见库。验证：仅勾选单库提问时引用来源限于该库；伪造无权库 id 的请求被 403 且界面有提示。

## 6. 管理页翻新（admin/pages）

- [x] 6.1 能力页：token 化统一设计语言（el-form/el-table 替换原生混搭）+ 名称/描述搜索过滤框；启停、新建、编辑、删除、MCP 重连能力不回退。验证：过滤即时收窄；五类既有操作逐一手测通过。
- [x] 6.2 评测审核台：候选案例列表（来源/问题/关联库/得分依据）、批准、拒绝、数据集查看；三类评测触发改结构化指标展示。验证：批准一条 low_score 候选后其出现在数据集视图且离开待审列表。
- [x] 6.3 用量页：summary 统计卡片 + recent 调用明细表格 + 刷新按钮。验证：打开即见结构化读数而非 JSON 文本块。

## 7. 整体回归

- [x] 7.1 `vue-tsc --noEmit && vite build` 全绿；六页面 × 双主题 × 宽窄视口手测清单完整过一遍。验证：类型与构建零错误；清单全部勾选。
- [x] 7.2 compose 冒烟：运行 `scripts/smoke_compose_e2e.py` 通过，确认 deprecated `POST /documents` 端点仍存活作为回退保障。验证：脚本退出码 0。
