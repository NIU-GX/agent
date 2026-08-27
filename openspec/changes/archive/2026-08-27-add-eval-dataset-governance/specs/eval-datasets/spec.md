# eval-datasets Specification(增量)

## Purpose

把评测数据集从仓库文件升级为一等实体:可列表、可打标、可版本化导入、可将 heading 锚点批量解析为真实文档 ID,消除 live 评测的占位 ID 问题。

## ADDED Requirements

### Requirement: 数据集实体管理

系统 SHALL 提供数据集实体(名称、描述、标签、当前版本、案例计数、锚点解析进度)的存储与查询,`GET /api/v1/eval/datasets` 返回实体列表及统计。

#### Scenario: 列表返回统计
- **WHEN** 存在一个含 21 个案例、其中 5 个已完成锚点解析的数据集
- **THEN** 列表项中案例数为 21、已解析数为 5,标签完整返回

### Requirement: 文件种子导入

系统 SHALL 支持将评测包内 JSONL 数据集导入为指定名称的实体初始版本(v1);同名实体重复导入 SHALL 返回既有实体而不重复创建。

#### Scenario: 首次导入创建 v1
- **WHEN** 以 name=X、file=rag_qa.jsonl 调用导入
- **THEN** 创建实体 X,其案例与文件行一一对应且版本号为 1

#### Scenario: 重复导入幂等
- **WHEN** 对已有实体 X 再次以相同参数导入
- **THEN** 返回既有实体 ID,不产生重复案例

### Requirement: 回流案例并入

系统 SHALL 支持将 badcase 审核队列中已批准且尚未并入的案例追加进指定数据集,并携带溯源字段。

#### Scenario: 批准案例入集
- **WHEN** 审批队列存在 2 条已批准且未同步的案例并触发并入
- **THEN** 数据集新增这 2 条案例,溯源字段(source/trace_id/reviewed_by)完整保留,重复触发不产生重复案例

### Requirement: 锚点批量解析

系统 SHALL 支持对包含 heading 锚点(golden_chunks)而缺少真实文档 ID 的案例执行批量解析:以案例问题发起检索探测,当命中锚点对应的文档唯一时回填 golden_doc_ids 并标记已解析;命中不唯一或无命中 SHALL 保持未解析状态。

#### Scenario: 唯一命中回填
- **WHEN** 某案例检索探测结果中有且仅有一个文档的 heading_path 命中其 golden_chunks
- **THEN** 该案例 golden_doc_ids 回填为该文档 ID,标记已解析

#### Scenario: 多义命中不回填
- **WHEN** 探测命中多个不同文档
- **THEN** 该案例保持未解析,不做猜测性回填

### Requirement: 评测运行可选数据集实体

`POST /api/v1/eval/runs` SHALL 支持通过 dataset_id 引用 DB 数据集实体执行评测;未提供时沿用文件名行为,保持向后兼容。

#### Scenario: 按 dataset_id 评测
- **WHEN** 以有效 dataset_id 触发 retrieval 评测
- **THEN** 使用该数据集实体的案例作为评测行,运行记录引用该实体
