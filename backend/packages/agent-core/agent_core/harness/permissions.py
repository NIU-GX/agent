"""工具权限引擎：allow / ask / deny 三态模式（ToolRegistry 门禁之外的外层防线）。

- 模式来源：settings 默认映射（agent_tool_permissions）+ 管理端动态覆盖（即时生效）
- ask：执行前经 LangGraph interrupt 中断，复用既有 HITL 恢复通道（hitl_required,
  kind=tool_permission）；批准则执行、拒绝则回灌 permission_denied 结果
- deny：不执行，直接回灌 ok:false / error_code=permission_denied 结果供模型改道
- 判定 MUST 先于工具真实执行；act 节点保证所有中断发生在任何副作用之前
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, ClassVar

from shared.config import settings
from shared.logging import get_logger

logger = get_logger(__name__)

MODE_ALLOW = "allow"
MODE_ASK = "ask"
MODE_DENY = "deny"
_VALID_MODES = frozenset({MODE_ALLOW, MODE_ASK, MODE_DENY})


def tool_error(*, error: str, error_code: str, fixable: bool = False, hint: str | None = None):
    out = {"ok": False, "error": error, "error_code": error_code, "fixable": fixable}
    if hint:
        out["hint"] = hint
    return out


def permission_denied_result(name: str) -> dict[str, Any]:
    return tool_error(
        error=f"permission denied for tool {name}",
        error_code="permission_denied",
        fixable=False,
        hint="该工具被权限策略拒绝；请改用其它工具或基于已有信息作答。",
    )


class PermissionEngine:
    """工具名 → allow/ask/deny 解析；动态覆盖即时生效于后续调用。"""

    #: 进程级管理端动态覆盖（工具名 → 模式）；由管理 API 写入
    _overrides: ClassVar[dict[str, str]] = {}

    @classmethod
    def set_override(cls, name: str, mode: str) -> None:
        """管理端动态覆盖；传 allow 或空串表示清除覆盖。"""
        mode = (mode or "").strip().lower()
        if not mode or mode == MODE_ALLOW:
            cls._overrides.pop(name, None)
            return
        if mode not in _VALID_MODES:
            raise ValueError(f"invalid permission mode: {mode}")
        cls._overrides[name] = mode

    @classmethod
    def clear_overrides(cls) -> None:
        cls._overrides.clear()

    def mode_for(self, name: str) -> str:
        override = PermissionEngine._overrides.get(name)
        if override in _VALID_MODES:
            return override
        configured = str((settings.agent_tool_permissions or {}).get(name) or "").strip().lower()
        if configured in _VALID_MODES:
            return configured
        return MODE_ALLOW


async def gate_calls(
    engine: PermissionEngine,
    calls: list[dict[str, Any]],
    interrupt_fn: Callable[[Any], Any],
) -> tuple[list[int], dict[int, dict[str, Any]]]:
    """对一步的全部候选调用做权限判定。

    返回 (放行下标列表, 拒绝结果映射)。ask 模式统一在此处中断一次——
    发生在任何真实执行之前，恢复后本函数重入时 interrupt() 直接取回人工决定，
    不产生重复副作用。
    """
    allowed: list[int] = []
    denied: dict[int, dict[str, Any]] = {}
    asks: list[int] = []

    for idx, call in enumerate(calls):
        mode = engine.mode_for(call["name"])
        if mode == MODE_DENY:
            denied[idx] = permission_denied_result(call["name"])
        elif mode == MODE_ASK:
            asks.append(idx)
        else:
            allowed.append(idx)

    if asks:
        decision = interrupt_fn(
            {
                "kind": "tool_permission",
                "calls": [
                    {
                        "call_id": calls[idx]["call_id"],
                        "name": calls[idx]["name"],
                        "arguments": calls[idx]["args"],
                    }
                    for idx in asks
                ],
                "message": "模型请求调用需要人工确认的工具",
            }
        )
        approved = True
        per_call: dict[str, bool] = {}
        if isinstance(decision, dict):
            approved = bool(decision.get("approved", True))
            raw = decision.get("decisions")
            if isinstance(raw, dict):
                per_call = {str(k): bool(v) for k, v in raw.items()}
        elif decision is False:
            approved = False
        for idx in asks:
            call = calls[idx]
            ok = bool(per_call.get(call["call_id"], approved))
            if ok:
                logger.info("tool %s approved via HITL", call["name"])
                allowed.append(idx)
            else:
                denied[idx] = permission_denied_result(call["name"])

    return allowed, denied
