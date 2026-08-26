# eval-regression-gate Specification(增量)

## Purpose

以持久化运行记录为基线,在发布前检测评测指标的显著劣化并阻断:让门禁从"绝对分数达标"升级为"不比上次绿的时候差",并容忍 LLM 输出的天然波动。

## ADDED Requirements

### Requirement: 基线标记

系统 SHALL 支持将某次运行标记为其 kind 的基线;每个 kind 同一时间至多有一个基线,新基线自动取代旧基线。

#### Scenario: 标记与取代
- **WHEN** 将运行 B 标记为 retrieval 基线而运行 A 是现任 retrieval 基线
- **THEN** B 成为唯一 retrieval 基线,A 的基线标记被清除

### Requirement: 运行对比

系统 SHALL 提供对比端点,输出两次运行的聚合指标差值与逐案例配对差异;仅同 kind 且同数据集引用的运行可比,否则 SHALL 拒绝并说明原因。指标方向 MUST 被正确处理(平均步数为低优指标,其余为高优指标)。

#### Scenario: 可比运行输出差异
- **WHEN** 对同 kind 同数据集的基线与新运行发起对比
- **THEN** 返回各聚合指标的差值、判定容差与逐案例配对结果(按问题文本配对)

#### Scenario: 不可比拒绝
- **WHEN** 对不同 kind 的两次运行发起对比
- **THEN** 返回 4xx 并说明不可比原因

### Requirement: 回归判定

当任一聚合指标沿不利方向变化且幅度超过容差(默认 0.02,n 与步数类除外按各自方向)时,对比结论 SHALL 判定为 regressed,并列出劣化指标与劣化案例清单;否则判定为 passed。

#### Scenario: 显著劣化判回归
- **WHEN** 基线 hit_at_k=0.95、新运行 0.85(容差 0.02)
- **THEN** 结论为 regressed 且 hit_at_k 在劣化指标列表中

#### Scenario: 容差内波动放行
- **WHEN** 基线 faithfulness=0.90、新运行 0.89(容差 0.02)
- **THEN** 结论为 passed

### Requirement: live gate 基线模式

发布前门禁脚本 SHALL 支持 `--baseline auto` 模式:触发评测取得新 run 后,取该 kind 当前基线做对比,回归时以非零码退出并输出劣化指标与案例清单;无基线时降级为单点阈值判定并在报告中注明。

#### Scenario: 有基线走对比
- **WHEN** 以 --baseline auto 执行且该 kind 存在基线
- **THEN** 报告含对比结论,regressed 时退出码非 0

#### Scenario: 无基线降级
- **WHEN** 该 kind 尚无基线
- **THEN** 仅执行 fail-under 阈值判定,报告注明 baseline=none

## ADDED Requirements(CI 接线)

CI SHALL 包含可选的 pre-deploy live gate job:配置了目标环境变量(EVAL_BASE_URL/EVAL_API_KEY)时执行 live gate,未配置时跳过且不影响流水线通过。
