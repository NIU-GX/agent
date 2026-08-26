# eval-online-judge Specification(增量)

## Purpose

在流量上建立主动的质量感知:定期抽样近期回答、rubric 化打分、检测分数漂移并告警,低分样本自动进入 badcase 队列;judge 自身可被人工标注校准。

## ADDED Requirements

### Requirement: 流量抽样评测

系统 SHALL 支持从近期会话中按配置抽样"用户问题 + 助手回答"对,经 llm-gateway 以 rubric 提示词打分(相关性与整体质量),逐条落库(会话/trace 关联);同一条回答 MUST NOT 被重复评分。手动触发与后台定时循环 SHALL 共用同一执行路径;后台循环默认关闭,须显式启用。

#### Scenario: 抽样评分去重
- **WHEN** 同一批会话消息被两次评测周期覆盖
- **THEN** 已评分的消息不会再次评分或产生重复记录

#### Scenario: 默认不启动
- **WHEN** 未开启在线评测开关时应用启动
- **THEN** 不创建任何后台评测任务

### Requirement: 漂移检测与告警

系统 SHALL 按滚动窗口(默认 24h)计算各评分指标均值,并与上一窗口比较:任一指标沿不利方向变化超过容差即判定漂移。配置了告警 webhook 时 MUST 推送告警;未配置时仅记录日志。低分样本 SHALL 自动归集进 badcase 候选队列(source=online_judge)。

#### Scenario: 显著下滑告警
- **WHEN** 当前窗口整体质量均值为 3.2、上一窗口 4.0、容差 0.5
- **THEN** 判定发生漂移并推送告警

#### Scenario: 低分自动回流
- **WHEN** 某样本整体质量评分低于等于 2
- **THEN** 该问题作为候选案例进入人工审核队列且来源标记为 online_judge

### Requirement: 在线指标查询

系统 SHALL 提供 `GET /api/v1/eval/online/metrics` 返回当前/上一窗口的指标均值、样本数、漂移判定与最近执行时间。

#### Scenario: 窗口趋势可见
- **WHEN** 已有两个窗口的评分数据
- **THEN** 指标响应含两窗口均值与漂移结论

### Requirement: judge 一致性校准

系统 SHALL 提供校准入口:输入带人工判定的样本(question/answer/human_verdict),judge 复评并输出一致率报告;无法给出判定的样本不计入分母。

#### Scenario: 一致率计算
- **WHEN** 输入 10 条人工标注样本,judge 正确复评其中 8 条
- **THEN** 报告一致率为 0.8 且 total=10
