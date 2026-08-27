"""Persistent Action planning, approval and execution orchestration."""

from __future__ import annotations

from typing import Any

from shared.platform import ActionStatus, Decision, PlatformErrorCode, PolicyInput, RunStatus
from shared.platform_store import PlatformStore

from agent_core.platform.broker import CapabilityBroker
from agent_core.platform.governance import PolicyDecisionPoint, redact


class ActionExecutor:
    def __init__(
        self,
        *,
        broker: CapabilityBroker,
        store: PlatformStore,
        policy: PolicyDecisionPoint | None = None,
    ) -> None:
        self.broker, self.store, self.policy = broker, store, policy or broker.policy

    async def plan(
        self,
        *,
        run_id: str,
        step_id: str,
        tenant_id: str,
        capability_id: str,
        release_id: str,
        arguments: dict[str, Any],
        idempotency_key: str,
        policy_input: PolicyInput,
        trace_id: str | None = None,
    ) -> dict[str, Any]:
        provider = self.broker._providers.get(capability_id)
        if provider is None:
            raise KeyError(capability_id)
        run = await self.store.get_run(run_id, tenant_id=tenant_id)
        if run is None:
            raise ValueError("run not found for tenant")
        step = await self.store.get_step(step_id, tenant_id=tenant_id)
        if step is None or step["run_id"] != run_id:
            raise ValueError("step not found for tenant")
        if not await self.store.budget_allows_action(run_id, tenant_id=tenant_id):
            return {
                "status": ActionStatus.DENIED.value,
                "error_code": PlatformErrorCode.BUDGET_EXCEEDED.value,
                "run_id": run_id,
            }
        if provider.manifest.side_effect or provider.manifest.risk_level.value in {
            "high",
            "critical",
        }:
            policy_input = policy_input.model_copy(
                update={"side_effect": True, "risk_level": provider.manifest.risk_level}
            )
        if run is not None and run["status"] == RunStatus.QUEUED.value:
            await self.store.update_run_status(run_id, RunStatus.RUNNING, tenant_id=tenant_id)
        decision = self.policy.evaluate(policy_input)
        action = await self.store.create_action(
            run_id=run_id,
            step_id=step_id,
            tenant_id=tenant_id,
            capability_id=capability_id,
            capability_version=provider.manifest.version,
            idempotency_key=idempotency_key,
            input_summary=capability_id,
            arguments=redact(arguments),
            trace_id=trace_id,
            policy_version=decision.policy_version,
        )
        if decision.decision == Decision.DENY:
            await self.store.update_action(
                action["id"],
                status=ActionStatus.DENIED,
                error_code=PlatformErrorCode.POLICY_DENIED.value,
            )
            await self.store.audit(
                tenant_id=tenant_id,
                event_type="action_denied",
                run_id=run_id,
                action_id=action["id"],
                policy_version=decision.policy_version,
                summary={"reason": decision.reason},
            )
            return {
                **action,
                "status": ActionStatus.DENIED.value,
                "decision": decision.model_dump(),
            }
        if decision.decision == Decision.ASK:
            action = (
                await self.store.update_action(action["id"], status=ActionStatus.AWAITING_APPROVAL)
                or action
            )
            approval = await self.store.create_approval(
                action_id=action["id"],
                run_id=run_id,
                tenant_id=tenant_id,
                request={
                    "principal_id": policy_input.principal_id,
                    "agent_release_id": release_id,
                    "capability_id": capability_id,
                    "resource": policy_input.resource,
                    "arguments": redact(arguments),
                    "risk_level": provider.manifest.risk_level.value,
                    "policy_version": decision.policy_version,
                },
            )
            action = (
                await self.store.set_action_approval(
                    action["id"], approval["id"], tenant_id=tenant_id
                )
                or action
            )
            await self.store.update_run_status(
                run_id, RunStatus.WAITING_APPROVAL, tenant_id=tenant_id
            )
            return {**action, "approval": approval, "decision": decision.model_dump()}
        action = (
            await self.store.update_action(action["id"], status=ActionStatus.APPROVED) or action
        )
        return {**action, "decision": decision.model_dump()}

    async def approve(
        self, *, approval_id: str, tenant_id: str, approved: bool, decided_by: str
    ) -> dict[str, Any] | None:
        approval = await self.store.decide_approval(
            approval_id, tenant_id=tenant_id, approved=approved, decided_by=decided_by
        )
        if approval is None:
            return None
        status = ActionStatus.APPROVED if approved else ActionStatus.DENIED
        action = await self.store.get_action(approval["action_id"], tenant_id=tenant_id)
        if action is not None:
            await self.store.update_action(
                action["id"],
                status=status,
                error_code=None if approved else PlatformErrorCode.POLICY_DENIED.value,
            )
            if approved:
                await self.store.update_run_status(
                    approval["run_id"], RunStatus.RUNNING, tenant_id=tenant_id
                )
        await self.store.audit(
            tenant_id=tenant_id,
            event_type="approval_decided",
            run_id=approval["run_id"],
            action_id=approval["action_id"],
            actor_id=decided_by,
            summary={"approved": approved},
        )
        return {"approval": approval, "action_id": approval["action_id"], "status": status.value}

    async def execute(
        self, *, action_id: str, tenant_id: str, release_id: str, policy_input: PolicyInput
    ) -> dict[str, Any] | None:
        action = await self.store.get_action(action_id, tenant_id=tenant_id)
        if action is None:
            return None
        if action["status"] not in {
            ActionStatus.APPROVED.value,
            ActionStatus.PLANNED.value,
        }:
            return action
        decision = self.policy.evaluate(policy_input)
        if decision.decision == Decision.DENY:
            return await self.store.update_action(
                action_id,
                status=ActionStatus.DENIED,
                expected_version=int(action["version"]),
                tenant_id=tenant_id,
                error_code=PlatformErrorCode.POLICY_DENIED.value,
            )
        claimed = await self.store.claim_action(
            action_id, expected_version=int(action["version"]), tenant_id=tenant_id
        )
        if claimed is None:
            return await self.store.get_action(action_id, tenant_id=tenant_id)
        result = await self.broker.invoke(
            action["capability_id"],
            action["arguments"],
            run_id=action["run_id"],
            release_id=release_id,
            policy_input=policy_input,
            approved=True,
            idempotency_key=str(action.get("idempotency_key") or action_id),
            capability_version=str(action.get("capability_version") or "1"),
        )
        status = (
            ActionStatus.UNKNOWN
            if result.error_code == PlatformErrorCode.TIMEOUT_UNKNOWN.value
            else (ActionStatus.SUCCEEDED if result.ok else ActionStatus.FAILED)
        )
        updated = await self.store.update_action(
            action_id,
            status=status,
            expected_version=int(claimed["version"]),
            result=result,
            error_code=result.error_code,
            tenant_id=tenant_id,
        )
        if updated is not None:
            await self.store.audit(
                tenant_id=tenant_id,
                event_type="action_completed",
                run_id=action["run_id"],
                action_id=action_id,
                policy_version=action.get("policy_version"),
                summary={
                    "status": updated["status"],
                    "error_code": result.error_code,
                    "request_id": result.request_id,
                },
            )
        return updated

    async def reconcile_unknown(
        self,
        *,
        action_id: str,
        tenant_id: str,
        verify: bool = True,
        retry: bool = False,
        max_retries: int = 1,
    ) -> dict[str, Any] | None:
        """Resolve an uncertain result; side-effecting writes are never blindly retried."""
        action = await self.store.get_action(action_id, tenant_id=tenant_id)
        if action is None or action["status"] != ActionStatus.UNKNOWN.value:
            return action
        provider = self.broker._providers.get(action["capability_id"])
        if provider is None:
            return action
        if verify and hasattr(provider, "verify"):
            arguments = action.get("arguments") or {}
            record_id = arguments.get("record_id")
            if record_id is not None:
                result = await provider.verify(str(record_id))
                if result.ok:
                    return await self.store.update_action(
                        action_id,
                        status=ActionStatus.SUCCEEDED,
                        expected_version=int(action["version"]),
                        result=result,
                        tenant_id=tenant_id,
                    )
        if retry and not provider.manifest.side_effect and int(action.get("attempt") or 0) < max_retries:
            claimed = await self.store.update_action(
                action_id,
                status=ActionStatus.EXECUTING,
                expected_version=int(action["version"]),
                tenant_id=tenant_id,
            )
            if claimed is not None:
                run = await self.store.get_run(action["run_id"], tenant_id=tenant_id)
                release_id = str((run or {}).get("agent_release_id") or "recovery")
                result = await self.broker.invoke(
                    action["capability_id"],
                    action.get("arguments") or {},
                    run_id=action["run_id"],
                    release_id=release_id,
                    policy_input=PolicyInput(
                        tenant_id=tenant_id,
                        principal_id="recovery",
                        capability_id=action["capability_id"],
                        operation="read",
                    ),
                    idempotency_key=f"{action['idempotency_key']}:retry",
                )
                status = (
                    ActionStatus.UNKNOWN
                    if result.error_code == PlatformErrorCode.TIMEOUT_UNKNOWN.value
                    else (ActionStatus.SUCCEEDED if result.ok else ActionStatus.FAILED)
                )
                return await self.store.update_action(
                    action_id,
                    status=status,
                    expected_version=int(claimed["version"]),
                    result=result,
                    error_code=result.error_code,
                    tenant_id=tenant_id,
                )
        return action
