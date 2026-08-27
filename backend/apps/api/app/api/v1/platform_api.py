"""Platform control-plane resources with API-key and tenant boundaries."""

# FastAPI dependencies are intentionally declared in endpoint signatures.
# ruff: noqa: B008

from __future__ import annotations

from typing import Any
from uuid import uuid4

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from pydantic import BaseModel, Field
from shared.config import settings
from shared.platform import ActionStatus, PlatformRunCreate, ReleaseStatus, RunStatus
from shared.platform_store import PlatformStore

from app.core.security import require_principal

router = APIRouter(tags=["platform"])


class AgentRequest(BaseModel):
    agent_id: str = Field(..., min_length=1, max_length=128)
    name: str = Field(..., min_length=1, max_length=256)
    config: dict[str, Any] = Field(default_factory=dict)


class AgentOnboardingRequest(BaseModel):
    agent_id: str = Field(..., min_length=1, max_length=128)
    name: str = Field(..., min_length=1, max_length=256)
    version: str = Field(default="v1", min_length=1, max_length=64)
    model: str = Field(default=settings.llm_chat_model, min_length=1, max_length=256)
    system_prompt: str = Field(default="", max_length=12000)
    capability_allowlist: list[str] = Field(default_factory=list)
    knowledge_base_ids: list[str] = Field(default_factory=list)
    max_steps: int = Field(default=100, ge=1, le=10000)
    max_duration_seconds: float = Field(default=3600, gt=0, le=86400)
    max_cost_usd: float = Field(default=10, ge=0, le=100000)


class ReleaseRequest(BaseModel):
    release_id: str | None = None
    agent_id: str
    version: str
    snapshot: dict[str, Any] = Field(default_factory=dict)
    gate: dict[str, Any] = Field(default_factory=dict)
    rollout: dict[str, Any] = Field(default_factory=dict)


class ReleaseGateRequest(BaseModel):
    passed: bool
    report: dict[str, Any] = Field(default_factory=dict)
    run_id: str | None = None


class ReleaseEvaluationGateRequest(BaseModel):
    baseline: dict[str, float] | None = None
    evaluations: list[dict[str, Any]] = Field(default_factory=list)
    thresholds: dict[str, float] = Field(default_factory=dict)
    tolerance: float = Field(default=0.02, ge=0)
    run_metrics: dict[str, float] = Field(default_factory=dict)


class ReleaseRolloutRequest(BaseModel):
    tenant_ids: list[str] = Field(default_factory=list)
    principal_ids: list[str] = Field(default_factory=list)
    percentage: float = Field(default=0, ge=0, le=100)


class PolicyRequest(BaseModel):
    policy_id: str
    version: str
    rules: list[dict[str, Any]] = Field(default_factory=list)


class TriggerRequest(BaseModel):
    trigger_id: str | None = None
    name: str
    source: str
    agent_release_id: str
    capability_allowlist: list[str] = Field(default_factory=list)
    resource_scope: dict[str, Any] = Field(default_factory=dict)
    budget: dict[str, Any] = Field(default_factory=dict)
    config: dict[str, Any] = Field(default_factory=dict)
    enabled: bool = True


class ApprovalRequest(BaseModel):
    approved: bool


def _store(request: Request) -> PlatformStore:
    store = getattr(request.app.state.container, "platform_store", None)
    if store is None:
        raise HTTPException(status_code=503, detail="platform store unavailable")
    return store


@router.get("/agents")
async def list_agents(request: Request, principal=Depends(require_principal)):
    return {"items": await _store(request).list_agents(tenant_id=principal.tenant_id)}


@router.post("/agents")
async def create_agent(body: AgentRequest, request: Request, principal=Depends(require_principal)):
    return await _store(request).upsert_agent(
        agent_id=body.agent_id, tenant_id=principal.tenant_id, name=body.name, config=body.config
    )


@router.post("/agents/onboard")
async def onboard_agent(
    body: AgentOnboardingRequest, request: Request, principal=Depends(require_principal)
):
    snapshot = {
        "model": body.model,
        "system_prompt": body.system_prompt,
        "capability_allowlist": body.capability_allowlist,
        "knowledge_base_ids": body.knowledge_base_ids,
        "budget": {
            "max_steps": body.max_steps,
            "max_duration_seconds": body.max_duration_seconds,
            "max_cost_usd": body.max_cost_usd,
        },
    }
    try:
        return await _store(request).create_agent_with_release(
            tenant_id=principal.tenant_id,
            agent_id=body.agent_id,
            name=body.name,
            version=body.version,
            snapshot=snapshot,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get("/capabilities")
async def list_platform_capabilities(request: Request, principal=Depends(require_principal)):
    return {"items": await _store(request).list_capabilities(tenant_id=principal.tenant_id)}


@router.post("/capabilities/health")
async def check_platform_capabilities(request: Request, principal=Depends(require_principal)):
    """Probe providers independently and persist health without deleting history."""
    broker = getattr(request.app.state.container, "capability_broker", None)
    if broker is None:
        raise HTTPException(status_code=503, detail="capability broker unavailable")
    checks = await broker.health_check_all()
    store = _store(request)
    for item in checks:
        await store.set_capability_health(
            item["capability_id"],
            version=item.get("version"),
            tenant_id=None,
            health=item["health"],
            error=item.get("error"),
        )
    return {"items": checks}


@router.get("/policies")
async def list_policies(request: Request, principal=Depends(require_principal)):
    # Policy rows are intentionally returned through a tenant-scoped query.
    from shared.platform_store import PolicyRow, _loads, _row
    from sqlalchemy import select

    async with _store(request).db.session() as session:
        rows = (
            (
                await session.execute(
                    select(PolicyRow)
                    .where(PolicyRow.tenant_id == principal.tenant_id)
                    .order_by(PolicyRow.created_at.desc())
                )
            )
            .scalars()
            .all()
        )
        return {"items": [{**_row(row), "rules": _loads(row.rules_json, [])} for row in rows]}


@router.post("/policies")
async def create_policy(
    body: PolicyRequest, request: Request, principal=Depends(require_principal)
):
    try:
        return await _store(request).create_policy(
            tenant_id=principal.tenant_id,
            policy_id=body.policy_id,
            version=body.version,
            rules=body.rules,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/releases")
async def list_releases(
    request: Request,
    agent_id: str | None = Query(default=None),
    principal=Depends(require_principal),
):
    return {
        "items": await _store(request).list_releases(
            tenant_id=principal.tenant_id, agent_id=agent_id
        )
    }


@router.get("/releases/{release_id}")
async def get_platform_release(
    release_id: str, request: Request, principal=Depends(require_principal)
):
    result = await _store(request).get_release(release_id, tenant_id=principal.tenant_id)
    if result is None:
        raise HTTPException(status_code=404, detail="release not found")
    return result


@router.post("/releases")
async def create_release(
    body: ReleaseRequest, request: Request, principal=Depends(require_principal)
):
    return await _store(request).create_release(
        release_id=body.release_id or str(uuid4()),
        tenant_id=principal.tenant_id,
        agent_id=body.agent_id,
        version=body.version,
        snapshot=body.snapshot,
        gate=body.gate,
        rollout=body.rollout,
    )


@router.post("/releases/{release_id}/transition")
async def transition_release(
    release_id: str, status: ReleaseStatus, request: Request, principal=Depends(require_principal)
):
    result = await _store(request).transition_release(
        release_id, status, tenant_id=principal.tenant_id
    )
    if result is None:
        raise HTTPException(status_code=409, detail="invalid release transition, tenant, or gate")
    return result


@router.post("/releases/{release_id}/gate")
async def update_platform_release_gate(
    release_id: str,
    body: ReleaseGateRequest,
    request: Request,
    principal=Depends(require_principal),
):
    result = await _store(request).update_release_gate(
        release_id,
        tenant_id=principal.tenant_id,
        gate={"passed": body.passed, **body.report, "run_id": body.run_id},
    )
    if result is None:
        raise HTTPException(status_code=409, detail="release gate cannot be updated")
    return result


@router.post("/releases/{release_id}/gate/evaluations")
async def update_release_gate_from_evaluations(
    release_id: str,
    body: ReleaseEvaluationGateRequest,
    request: Request,
    principal=Depends(require_principal),
):
    from agent_core.platform.lifecycle import release_gate_from_evaluations

    report = release_gate_from_evaluations(
        release_id=release_id,
        baseline=body.baseline,
        evaluations=body.evaluations,
        thresholds=body.thresholds,
        tolerance=body.tolerance,
        run_metrics=body.run_metrics,
    )
    result = await _store(request).update_release_gate(
        release_id,
        tenant_id=principal.tenant_id,
        gate={"passed": report["gate"]["passed"], **report},
    )
    if result is None:
        raise HTTPException(status_code=409, detail="release gate cannot be updated")
    return result


@router.post("/releases/{release_id}/rollout")
async def update_platform_release_rollout(
    release_id: str,
    body: ReleaseRolloutRequest,
    request: Request,
    principal=Depends(require_principal),
):
    result = await _store(request).update_release_rollout(
        release_id,
        tenant_id=principal.tenant_id,
        rollout=body.model_dump(),
    )
    if result is None:
        raise HTTPException(status_code=409, detail="release rollout cannot be updated")
    return result


@router.get("/runs/{run_id}")
async def get_platform_run(run_id: str, request: Request, principal=Depends(require_principal)):
    result = await _store(request).get_run(run_id, tenant_id=principal.tenant_id)
    if result is None:
        raise HTTPException(status_code=404, detail="run not found")
    return result


@router.get("/runs")
async def list_platform_runs(
    request: Request,
    status: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    principal=Depends(require_principal),
):
    return {
        "items": await _store(request).list_runs(
            tenant_id=principal.tenant_id, status=status, limit=limit
        )
    }


@router.post("/runs")
async def create_platform_run(
    body: PlatformRunCreate, request: Request, principal=Depends(require_principal)
):
    if body.tenant_id != principal.tenant_id or body.principal_id != principal.id:
        raise HTTPException(
            status_code=403, detail="run identity does not match authenticated principal"
        )
    return await _store(request).create_run(body)


@router.get("/actions")
async def list_platform_actions(
    request: Request,
    run_id: str | None = Query(default=None),
    status: str | None = Query(default=None),
    principal=Depends(require_principal),
):
    return {
        "items": await _store(request).list_actions(
            tenant_id=principal.tenant_id, run_id=run_id, status=status
        )
    }


@router.get("/actions/{action_id}")
async def get_platform_action(
    action_id: str, request: Request, principal=Depends(require_principal)
):
    result = await _store(request).get_action(action_id, tenant_id=principal.tenant_id)
    if result is None:
        raise HTTPException(status_code=404, detail="action not found")
    return result


@router.post("/actions/{action_id}/approve")
async def approve_platform_action(
    action_id: str,
    body: ApprovalRequest,
    request: Request,
    principal=Depends(require_principal),
):
    store = _store(request)
    action = await store.get_action(action_id, tenant_id=principal.tenant_id)
    if action is None:
        raise HTTPException(status_code=404, detail="action not found")
    if action["status"] != ActionStatus.AWAITING_APPROVAL.value:
        raise HTTPException(status_code=409, detail="action is not awaiting approval")
    from shared.platform_store import PlatformApprovalRow
    from sqlalchemy import select

    async with store.db.session() as session:
        approval = (
            await session.execute(
                select(PlatformApprovalRow).where(PlatformApprovalRow.action_id == action_id)
            )
        ).scalar_one_or_none()
        if approval is None:
            raise HTTPException(status_code=409, detail="approval request not found")
        approval_id = approval.id
    decided = await store.decide_approval(
        approval_id, tenant_id=principal.tenant_id, approved=body.approved, decided_by=principal.id
    )
    if decided is None:
        raise HTTPException(status_code=409, detail="approval already decided")
    await store.update_action(
        action_id,
        status=ActionStatus.APPROVED if body.approved else ActionStatus.DENIED,
        error_code=None if body.approved else "policy_denied",
    )
    if body.approved:
        await store.update_run_status(
            action["run_id"], RunStatus.RUNNING, tenant_id=principal.tenant_id
        )
    await store.audit(
        tenant_id=principal.tenant_id,
        event_type="approval_decided",
        run_id=action["run_id"],
        action_id=action_id,
        actor_id=principal.id,
        summary={"approved": body.approved},
    )
    return {
        "approval": decided,
        "action": await store.get_action(action_id, tenant_id=principal.tenant_id),
    }


@router.get("/triggers")
async def list_triggers(request: Request, principal=Depends(require_principal)):
    return {"items": await _store(request).list_triggers(tenant_id=principal.tenant_id)}


@router.post("/triggers")
async def create_trigger(
    body: TriggerRequest, request: Request, principal=Depends(require_principal)
):
    return await _store(request).create_trigger(
        trigger_id=body.trigger_id or str(uuid4()),
        tenant_id=principal.tenant_id,
        name=body.name,
        source=body.source,
        agent_release_id=body.agent_release_id,
        capability_allowlist=body.capability_allowlist,
        resource_scope=body.resource_scope,
        budget=body.budget,
        config=body.config,
        enabled=body.enabled,
    )


@router.post("/triggers/{trigger_id}/events", status_code=202)
async def receive_trigger_event(
    trigger_id: str,
    body: dict[str, Any],
    request: Request,
    event_id: str | None = Query(default=None, min_length=1, max_length=256),
    source: str = Query(..., min_length=1, max_length=128),
    signature: str | None = Query(default=None),
    timestamp: float | None = Query(default=None),
    x_event_id: str | None = Header(default=None, alias="X-Event-ID"),
    x_signature: str | None = Header(default=None, alias="X-Signature"),
    x_timestamp: float | None = Header(default=None, alias="X-Timestamp"),
    principal=Depends(require_principal),
):
    from agent_core.platform.triggers import TriggerRuntime, TriggerValidationError

    store = _store(request)
    trigger = await store.get_trigger(trigger_id, tenant_id=principal.tenant_id)
    if trigger is None:
        raise HTTPException(status_code=404, detail="trigger not found")
    effective_event_id = event_id or x_event_id
    if not effective_event_id:
        raise HTTPException(status_code=400, detail="event id is required")
    try:
        event = await TriggerRuntime(
            store,
            dispatcher=getattr(request.app.state.container, "trigger_dispatcher", None),
        ).accept(
            trigger,
            tenant_id=principal.tenant_id,
            source=source,
            event_id=effective_event_id,
            payload=body,
            signature=signature or x_signature,
            timestamp=timestamp if timestamp is not None else x_timestamp,
        )
    except TriggerValidationError as exc:
        await store.audit(
            tenant_id=principal.tenant_id,
            event_type="trigger_rejected",
            actor_id=principal.id,
            summary={"trigger_id": trigger_id, "source": source, "reason": str(exc)},
        )
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "status": "duplicate" if event["duplicate"] else "queued",
        "run_id": event.get("run_id"),
        "event_id": effective_event_id,
    }


@router.get("/audit")
async def list_audit(
    request: Request,
    run_id: str | None = Query(default=None),
    action_id: str | None = Query(default=None),
    principal=Depends(require_principal),
):
    return {
        "items": await _store(request).list_audit(
            tenant_id=principal.tenant_id, run_id=run_id, action_id=action_id
        )
    }
