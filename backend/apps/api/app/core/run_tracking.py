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
from shared.platform import ActionStatus, PlatformRunCreate, RunStatus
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
    principal_id: str = "unknown",
    strategy: str | None = None,
    platform_store: Any | None = None,
    platform_metrics: Any | None = None,
    release_id: str = "legacy",
    release_snapshot: dict[str, Any] | None = None,
    platform_budget: dict[str, Any] | None = None,
) -> AsyncIterator[Any]:
    """包装 run_stream：登记 running，终结路径经 finally 写终态。"""
    registered = False
    status: str = STATUS_RUNNING
    error_msg: str | None = None
    metrics: dict[str, int] = {}
    trace_id: str | None = None
    langfuse_url: str | None = None
    platform_step_id: str | None = None
    platform_actions: dict[str, str] = {}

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

    if platform_store is not None and tenant_id:
        try:
            await platform_store.create_run(
                PlatformRunCreate(
                    tenant_id=tenant_id,
                    principal_id=principal_id,
                    agent_release_id=release_id,
                    trigger_source="chat",
                    budget=platform_budget or {},
                    release_snapshot=release_snapshot or {"legacy": True},
                ),
                run_id=run_id,
            )
        except Exception as exc:  # noqa: BLE001 — platform projection cannot break SSE
            logger.warning("platform run create failed: %s", exc)

    try:
        async for event in events:
            data = event.data or {}
            event_type = getattr(event, "type", "")
            trace_id = data.get("trace_id") or trace_id
            if platform_store is not None and tenant_id:
                try:
                    if event_type == "run_started":
                        await platform_store.update_run_status(
                            run_id, RunStatus.RUNNING, tenant_id=tenant_id
                        )
                        step = await platform_store.create_step(
                            run_id=run_id,
                            tenant_id=tenant_id,
                            step_number=1,
                            kind="agent_decision",
                            input_summary="chat run",
                        )
                        platform_step_id = step["id"]
                    elif event_type == "tool_call" and platform_step_id:
                        call_id = str(data.get("call_id") or data.get("name") or "unknown")
                        action = await platform_store.create_action(
                            run_id=run_id,
                            step_id=platform_step_id,
                            tenant_id=tenant_id,
                            capability_id=str(data.get("name") or "unknown"),
                            capability_version="1",
                            idempotency_key=call_id,
                            input_summary=str(data.get("name") or "")[:256],
                            trace_id=trace_id,
                        )
                        claimed = await platform_store.claim_action(
                            action["id"], expected_version=action["version"]
                        )
                        if claimed is not None:
                            action = claimed
                        platform_actions[call_id] = action["id"]
                        if platform_metrics is not None:
                            platform_metrics.counters["platform_actions_planned_total"] += 1
                    elif event_type == "tool_result":
                        call_id = str(data.get("call_id") or "")
                        action_id = platform_actions.get(call_id)
                        if action_id:
                            await platform_store.update_action(
                                action_id,
                                status=ActionStatus.SUCCEEDED
                                if data.get("ok", True)
                                else ActionStatus.FAILED,
                                expected_version=1,
                                result={
                                    "ok": bool(data.get("ok", True)),
                                    "error_code": data.get("error_code"),
                                },
                                error_code=data.get("error_code"),
                            )
                    elif event_type == "hitl_required":
                        await platform_store.update_run_status(
                            run_id, RunStatus.WAITING_APPROVAL, tenant_id=tenant_id
                        )
                    elif event_type == "run_finished":
                        await platform_store.update_run_status(
                            run_id, RunStatus.SUCCEEDED, tenant_id=tenant_id
                        )
                    elif event_type == "run_failed":
                        await platform_store.update_run_status(
                            run_id,
                            RunStatus.FAILED,
                            tenant_id=tenant_id,
                            error_message=str(data.get("message") or "run failed"),
                        )
                except Exception as exc:  # noqa: BLE001 — projection failures are non-fatal
                    logger.warning("platform run projection failed: %s", exc)
            if getattr(event, "type", "") == "run_finished":
                status = STATUS_SUCCEEDED
                if platform_metrics is not None:
                    platform_metrics.record_run("succeeded")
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
                if platform_metrics is not None:
                    platform_metrics.record_run("failed")
                error_msg = str(data.get("message") or "unknown error")
                trace_id = data.get("trace_id") or trace_id
            elif getattr(event, "type", "") == "hitl_required":
                # 中断等待人工：本行以 awaiting_hitl 收尾；恢复段由新 run 登记
                status = STATUS_AWAITING_HITL
                trace_id = data.get("trace_id") or trace_id
                langfuse_url = data.get("langfuse_url") or langfuse_url
                if platform_metrics is not None:
                    platform_metrics.record_run("waiting_approval")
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
