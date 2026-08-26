"""spawn_subagent 元工具：派生隔离上下文的嵌套 harness loop，替代固定 fan-out 图。

- 隔离：独立 thread_id、独立 trace span、独立 transcript（仅含 goal 与受限工具目录）
- 受限工具集 = 入参白名单 ∩ 父级已解锁工具；core/meta 仍按既有层级规则可见
- 深度限制 1：子代理不注入任何 meta 工具 schema；即便模型强行调用也回灌
  error_code=subagent_depth 的失败结果
- 超时 subagent_timeout_sec 后以失败结果返回父循环，父 run 不失败
"""

from __future__ import annotations

import asyncio
from typing import Any

from shared.config import settings
from shared.logging import get_logger
from shared.schemas import AgentStrategy

from agent_core.harness.events import SUBAGENT_TOOL

logger = get_logger(__name__)


def spawn_subagent_schema() -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": SUBAGENT_TOOL,
            "description": (
                "派生一个隔离子代理完成自包含子任务：独立上下文运行，只返回最终结论与引用。"
                "goal 必须自包含（子代理看不到父会话）；tools 为该任务所需工具白名单（可选）。"
                "适合可并行的独立子任务；不要用于简单问答。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "goal": {
                        "type": "string",
                        "minLength": 1,
                        "description": "子任务目标（自包含、非空）",
                    },
                    "tools": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "允许子代理使用的工具名白名单（与已解锁工具取交集）",
                    },
                },
                "required": ["goal"],
                "additionalProperties": False,
            },
        },
    }


def register_spawn_subagent(tools: Any, runtime: Any) -> None:
    """把 spawn_subagent 注册进 ToolRegistry（tier=meta，默认对模型可见）。"""
    from agent_core.tools.guard import tool_error as guard_tool_error

    async def _handler(arguments: dict[str, Any]) -> dict[str, Any]:
        state = arguments.get("__state__") or {}
        goal = str(arguments.get("goal") or "").strip()
        if not goal:
            return guard_tool_error(
                error="spawn_subagent requires non-empty goal",
                error_code="invalid_args",
                fixable=True,
                hint="goal 写清自包含的子任务目标。",
            )
        depth = int(state.get("depth") or 0)
        if depth >= 1:
            # 双保险：schema 已排除 meta 工具，模型强行调用时回灌深度错误供改道
            return {
                "ok": False,
                "error": "subagent nesting depth limit exceeded",
                "error_code": "subagent_depth",
                "fixable": False,
                "hint": "子代理不能再派生子代理；请直接用现有工具完成任务。",
            }

        requested = [str(t) for t in (arguments.get("tools") or []) if str(t).strip()]
        parent_unlocked = set(state.get("unlocked_tools") or [])
        child_unlocked = sorted(set(requested) & parent_unlocked)

        collected = await _run_child(
            runtime,
            goal=goal,
            child_unlocked=child_unlocked,
            parent_state=state,
        )
        if collected.get("timeout"):
            return {
                "ok": False,
                "error": f"subagent timeout after {settings.subagent_timeout_sec}s",
                "error_code": "subagent_timeout",
                "fixable": False,
                "hint": "子任务超时；可拆小 goal 或减少工具后重试。",
            }
        result: dict[str, Any] = {
            "ok": bool(collected.get("ok")),
            "answer": str(collected.get("answer") or ""),
            "citations": list(collected.get("citations") or []),
        }
        usage = collected.get("usage")
        if usage:
            # 内部字段：act 节点合并进父 run 度量后从回灌内容剥离
            result["_usage"] = usage
        return result

    tools.register(
        SUBAGENT_TOOL,
        spawn_subagent_schema(),
        _handler,
        tier="meta",
        source="meta",
        enabled=True,
    )


async def _run_child(
    runtime: Any,
    *,
    goal: str,
    child_unlocked: list[str],
    parent_state: dict[str, Any],
) -> dict[str, Any]:
    """以嵌套 run_stream 运行子代理并收集结果；超时不向上抛。"""
    parent_thread = str(parent_state.get("thread_id") or "") or None
    out: dict[str, Any] = {"ok": False, "answer": "", "citations": [], "usage": {}}
    try:
        async with asyncio.timeout(settings.subagent_timeout_sec):
            async for ev in runtime.run_stream(
                message=goal,
                strategy=AgentStrategy.REACT,
                enable_rag=True,
                session_id=None,  # 子代理独立 thread，不复用父 checkpoint thread
                retrieval_scope=dict(parent_state.get("retrieval_scope") or {}),
                depth=1,
                fixed_policy="react",
                forced_unlocked=child_unlocked,
                trace_name="agent.subagent",
                parent_thread_id=parent_thread,
            ):
                data = ev.data or {}
                if ev.type == "citation":
                    out["citations"] = list(data.get("citations") or [])
                elif ev.type == "run_finished":
                    out["ok"] = str(data.get("status") or "succeeded") == "succeeded"
                    out["answer"] = str(data.get("answer") or "")
                    merged = {str(c.get("chunk_id")): c for c in out["citations"]}
                    for c in data.get("citations") or []:
                        merged[str(c.get("chunk_id"))] = c
                    out["citations"] = list(merged.values())
                    usage = data.get("usage") or {}
                    out["usage"] = {
                        "prompt_tokens": int(usage.get("prompt_tokens") or 0),
                        "completion_tokens": int(usage.get("completion_tokens") or 0),
                        "steps": int(usage.get("steps") or 0),
                    }
    except TimeoutError:
        logger.warning("subagent timeout: %s", goal[:80])
        out["timeout"] = True
    except Exception as exc:  # noqa: BLE001 — 子代理异常按失败结果返回，父循环继续
        logger.warning("subagent failed: %s", exc)
        out["ok"] = False
        out["error"] = str(exc)
    return out
