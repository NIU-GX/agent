# chat/message-rendering Specification

## Purpose
定义助手回答的渲染与交互行为契约：Markdown 正确渲染且防注入、流式渐进呈现、滚动纪律，以及消息级操作（复制、反馈上报）。

## Requirements

### Requirement: Markdown 渲染
助手消息 SHALL 以 Markdown 渲染：标题、列表、表格、链接、行内代码、围栏代码块等常见语法正确呈现；代码块 SHALL 有代码高亮与复制按钮。原始 HTML 默认不执行，渲染结果 MUST 经过消毒以防脚本注入。

#### Scenario: 常见语法正确渲染
- **WHEN** 回答包含二级标题、无序列表、表格与 Python 围栏代码块
- **THEN** 各元素分别渲染为对应样式，代码块带高亮与复制按钮

#### Scenario: 恶意内容被消毒
- **WHEN** 回答文本中包含 `<script>` 或 `onclick` 注入片段
- **THEN** 页面不执行任何注入脚本，相关内容以纯文本呈现或不输出

#### Scenario: 复制代码块
- **WHEN** 用户点击某代码块的复制按钮
- **THEN** 剪贴板获得该代码块纯文本内容

### Requirement: 流式增量渲染
流式生成期间，已到达的部分回答 SHALL 以增量 Markdown 形式实时呈现（而非等待完成后一次性渲染），并有明确的生成中指示；生成完成后以 final 内容为准。

#### Scenario: 生成过程可见
- **WHEN** 回答正在流式生成
- **THEN** 界面持续增长地显示已生成部分的渲染结果，并存在进行中指示（如光标）

### Requirement: 滚动纪律
流式期间视图 SHALL 自动滚动跟随最新内容；当用户向上滚动查看历史时 MUST 暂停自动滚动；用户回到底部附近后自动滚动恢复。

#### Scenario: 上翻不被拽回
- **WHEN** 生成过程中用户向上滚动阅读先前内容
- **THEN** 视图停留在用户所在位置，不强制跳回底部

#### Scenario: 回到底部恢复跟随
- **WHEN** 用户滚回距底部很近的位置
- **THEN** 自动滚动恢复，继续跟随新生成内容

### Requirement: 消息级操作
每条助手回答 SHALL 提供复制操作（复制纯文本）；SHALL 提供正 / 负反馈控件，其中负反馈 MUST 上报至 /chat/feedback 并携带会话与追踪标识（session_id、run_id / trace_id）。

#### Scenario: 复制整条回答
- **WHEN** 用户点击某条回答的复制按钮
- **THEN** 剪贴板获得该回答的纯文本全文

#### Scenario: 负反馈归集 badcase
- **WHEN** 用户对某条回答点踩并提交
- **THEN** /chat/feedback 收到含 session_id 与 trace/run 标识的负反馈，评测侧可归集该案例

### Requirement: 过程与错误可见性
工具调用、思考步骤、引用等执行过程 SHALL 保持可折叠查看（沿用现有 activity 事件流语义）；error 事件 SHALL 以醒目样式呈现且不得静默吞掉。Langfuse 追踪入口 SHALL 保留。

#### Scenario: 过程折叠展开
- **WHEN** 一次包含工具调用的对话结束后用户点击「查看过程」
- **THEN** 按时间序展示路由、策略、工具调用等步骤

#### Scenario: 错误不被吞掉
- **WHEN** SSE 流推送 error 事件
- **THEN** 界面出现明显的错误提示内容
