# ADR 0001: 平台原语与依赖方向

## 决策

平台核心只依赖共享契约和抽象接口。`Run`、`Step`、`Action`、`Checkpoint`、`Capability`、`Policy`、`Release`、`Trigger` 与 `AuditRecord` 是平台事实对象；RAG、MCP、Skill 和具体企业服务只能通过 Provider/Adapter 接入。

依赖方向固定为：

```text
shared schemas/store <- agent-core contracts <- app/API assembly
                                      ^
                         provider adapters (HTTP/SDK/MCP/RAG)
```

`agent-core` 不导入具体业务服务、RAG 实现或 MCP SDK。Transport、凭证和连接池由 Provider 管理，模型只接触 `CapabilityManifest` 的业务 Schema。所有外部动作都先经过 Release allowlist、Policy Decision Point、参数校验和 Action 记录。

## 状态与可靠性边界

Run 和 Action 使用显式状态机与版本条件更新。重复投递只能抢占一个 Action；已确认成功的动作不重复发起。外部写入超时只能进入 `unknown` 并先验证，平台不承诺跨服务 exactly-once 或自动补偿。

## 验证

`tests/test_platform_contracts.py` 覆盖枚举序列化、非法状态转换、租户过滤、Action 幂等抢占、Provider 替换、凭证脱敏和 Fake Provider 的超时/重复调用行为。
