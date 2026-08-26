# Agent 评测方法体系

评测按层次组织：检索质量、生成质量、行为轨迹三层指标，加上线上 badcase 回流闭环。

## 检索质量指标

Hit@k 衡量 top-k 结果中是否出现黄金文档；MRR 关注第一条相关结果的排名倒数；
nDCG@k 综合评价整个排序列表的质量。chunk 级则考察 context precision 与 context recall。

## 生成质量指标

faithfulness（忠实度）衡量答案是否被检索上下文支持，用于抑制幻觉；
relevancy（相关性）衡量答案是否切题。两者通常由 LLM-as-judge 按评分规则打分。

## 轨迹评测

轨迹评测关注 agent 的行为而非单句答案：工具与技能选择是否正确、步数是否收敛、
最终答案是否包含关键要素（success_contains）。工具正确率可用子集匹配或 DeepEval 判定。

## badcase 回流闭环

用户负反馈、重排低分等信号触发候选案例归集；人工审核确认黄金来源后案例进入离线数据集，
行内携带 trace_id、run_id 等溯源字段，保证每条评测数据可追溯到线上现场。
