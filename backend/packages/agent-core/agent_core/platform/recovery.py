"""Restart-safe recovery for persisted platform runs and actions."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from shared.platform import ActionStatus, RunStatus
from shared.platform_store import PlatformStore


class RecoveryCoordinator:
    """Reconcile durable facts before handing a run back to its graph consumer.

    An action observed as executing after a process restart is uncertain: the
    external provider may already have accepted it. It is therefore moved to
    ``unknown`` and requires explicit verification. Only actions supplied to
    ``execute_action`` are resumed automatically.
    """

    def __init__(self, store: PlatformStore) -> None:
        self.store = store

    async def recover_run(
        self,
        run_id: str,
        *,
        tenant_id: str,
        execute_action: Callable[[dict[str, Any]], Awaitable[Any]] | None = None,
        resume_graph: Callable[[dict[str, Any], dict[str, Any]], Awaitable[Any]] | None = None,
    ) -> dict[str, Any] | None:
        run = await self.store.get_run(run_id, tenant_id=tenant_id)
        if run is None:
            return None
        if run["status"] not in {
            RunStatus.QUEUED.value,
            RunStatus.RUNNING.value,
            RunStatus.WAITING_APPROVAL.value,
        }:
            return {"run": run, "recovered_actions": [], "unknown_actions": [], "resumed": False}

        actions = await self.store.list_actions(tenant_id=tenant_id, run_id=run_id)
        unknown_actions: list[str] = []
        resumed_actions: list[str] = []
        for action in actions:
            if action["status"] == ActionStatus.EXECUTING.value:
                changed = await self.store.update_action(
                    action["id"],
                    status=ActionStatus.UNKNOWN,
                    expected_version=int(action["version"]),
                    tenant_id=tenant_id,
                    error_code="process_restarted_before_result",
                )
                if changed is not None:
                    unknown_actions.append(action["id"])
            elif action["status"] in {
                ActionStatus.PLANNED.value,
                ActionStatus.APPROVED.value,
            } and execute_action is not None:
                latest = await self.store.get_action(action["id"], tenant_id=tenant_id)
                if latest is not None:
                    await execute_action(latest)
                    resumed_actions.append(action["id"])

        checkpoint = await self.store.get_checkpoint(run_id, tenant_id=tenant_id)
        resumed = False
        if resume_graph is not None and checkpoint is not None:
            await resume_graph(checkpoint.get("state") or {}, checkpoint)
            resumed = True
        return {
            "run": await self.store.get_run(run_id, tenant_id=tenant_id),
            "checkpoint": checkpoint,
            "recovered_actions": resumed_actions,
            "unknown_actions": unknown_actions,
            "resumed": resumed,
        }

    async def recover_pending(
        self,
        *,
        tenant_id: str | None = None,
        limit: int = 100,
        execute_action: Callable[[dict[str, Any]], Awaitable[Any]] | None = None,
        resume_graph: Callable[[dict[str, Any], dict[str, Any]], Awaitable[Any]] | None = None,
    ) -> list[dict[str, Any]]:
        runs = await self.store.list_recoverable_runs(tenant_id=tenant_id, limit=limit)
        results: list[dict[str, Any]] = []
        for run in runs:
            result = await self.recover_run(
                run["id"],
                tenant_id=run["tenant_id"],
                execute_action=execute_action,
                resume_graph=resume_graph,
            )
            if result is not None:
                results.append(result)
        return results
