"""run_stream 事件流 → agent_runs 运行登记包装。

- 开始（run_started）即登记 running 行
- 终态统一经 finally 兜底写入：succeeded / failed / awaiting_hitl，
  任何异常路径不遗留悬挂 running 行
- 度量（steps/tokens/compactions）从 run_finished 载荷采集；采集失败只记日志，
  不影响事件转发与运行本身
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

from shared.logging import get_logger
from shared.run_store import (
    STATUS_AWAITING_HITL,
    STATUS_FAILED,
    STATUS_RUNNING,
    STATUS_SUCCEEDED,
)

logger = get_logger(__name__)


async def track_run(
    store: Any,
    events: AsyncIterator[Any],
    *,
    run_id: str,
    session_id: str,
    tenant_id: str | None = None,
    strategy: str | None = None,
) -> AsyncIterator[Any]:
    """包装 run_stream：登记 running，终结路径经 finally 写终态。"""
    registered = False
    status: str = STATUS_RUNNING
    error_msg: str | None = None
    metrics: dict[str, int] = {}
    trace_id: str | None = None
    langfuse_url: str | None = None

    if store is not None:
        try:
            await store.create(
                run_id=run_id,
                session_id=session_id,
                strategy=strategy,
                tenant_id=tenant_id,
                status=STATUS_RUNNING,
            )
            registered = True
        except Exception as exc:  # noqa: BLE001 — 登记失败不影响对话
            logger.warning("agent run create failed: %s", exc)

    try:
        async for event in events:
            data = event.data or {}
            if getattr(event, "type", "") == "run_finished":
                status = STATUS_SUCCEEDED
                usage = data.get("usage") or {}
                metrics = {
                    "steps": int(usage.get("steps") or 0),
                    "prompt_tokens": int(usage.get("prompt_tokens") or 0),
                    "completion_tokens": int(usage.get("completion_tokens") or 0),
                    "compactions": int(usage.get("compactions") or 0),
                }
                trace_id = data.get("trace_id") or trace_id
                langfuse_url = data.get("langfuse_url") or langfuse_url
            elif getattr(event, "type", "") == "run_failed":
                status = STATUS_FAILED
                error_msg = str(data.get("message") or "unknown error")
                trace_id = data.get("trace_id") or trace_id
            elif getattr(event, "type", "") == "hitl_required":
                # 中断等待人工：本行以 awaiting_hitl 收尾；恢复段由新 run 登记
                status = STATUS_AWAITING_HITL
                trace_id = data.get("trace_id") or trace_id
                langfuse_url = data.get("langfuse_url") or langfuse_url
            yield event
    except Exception as exc:
        status = STATUS_FAILED
        error_msg = str(exc)
        raise
    finally:
        if store is not None and registered:
            try:
                await store.finish(
                    run_id,
                    status,
                    error=error_msg if status == STATUS_FAILED else None,
                    trace_id=trace_id,
                    langfuse_url=langfuse_url,
                    **metrics,
                )
            except Exception as exc:  # noqa: BLE001 — 终态写失败仅记日志
                logger.warning("agent run finish failed: %s", exc)
