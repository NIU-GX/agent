"""Persistence for platform facts. All query methods accept tenant_id explicitly."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from sqlalchemy import (
    DateTime,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    select,
    update,
)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Mapped, mapped_column

from shared.db import Base, Database
from shared.platform import (
    ACTION_TRANSITIONS,
    RUN_TRANSITIONS,
    ActionStatus,
    CapabilityManifest,
    InvokeResult,
    PlatformRunCreate,
    ReleaseStatus,
    RunStatus,
)


def _now() -> datetime:
    return datetime.now(UTC)


def _json(value: Any) -> str:
    return json.dumps(value if value is not None else {}, ensure_ascii=False, default=str)


def _loads(value: str | None, default: Any) -> Any:
    try:
        return json.loads(value or "")
    except (TypeError, json.JSONDecodeError):
        return default


def _age_seconds(value: datetime) -> float:
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return (datetime.now(UTC) - value).total_seconds()


class PlatformRunRow(Base):
    __tablename__ = "platform_runs"
    __table_args__ = (Index("ix_platform_runs_tenant_created", "tenant_id", "created_at"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True)
    principal_id: Mapped[str] = mapped_column(String(128), index=True)
    agent_release_id: Mapped[str] = mapped_column(String(128), index=True)
    trigger_source: Mapped[str] = mapped_column(String(64), default="chat")
    trace_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(32), default=RunStatus.QUEUED.value, index=True)
    current_step_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    budget_json: Mapped[str] = mapped_column(Text, default="{}")
    release_snapshot_json: Mapped[str] = mapped_column(Text, default="{}")
    version: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)


class PlatformStepRow(Base):
    __tablename__ = "platform_steps"
    __table_args__ = (UniqueConstraint("run_id", "step_number", name="uq_platform_step_number"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    run_id: Mapped[str] = mapped_column(String(64), index=True)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True)
    step_number: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(64), default="decision")
    status: Mapped[str] = mapped_column(String(32), default="pending")
    input_summary: Mapped[str] = mapped_column(Text, default="")
    output_summary: Mapped[str] = mapped_column(Text, default="")
    version: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class PlatformActionRow(Base):
    __tablename__ = "platform_actions"
    __table_args__ = (
        UniqueConstraint(
            "run_id", "step_id", "idempotency_key", name="uq_platform_action_idempotency"
        ),
        Index("ix_platform_actions_tenant_status", "tenant_id", "status"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    run_id: Mapped[str] = mapped_column(String(64), index=True)
    step_id: Mapped[str] = mapped_column(String(64), index=True)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True)
    capability_id: Mapped[str] = mapped_column(String(256), index=True)
    capability_version: Mapped[str] = mapped_column(String(64), default="1")
    policy_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    approval_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    idempotency_key: Mapped[str] = mapped_column(String(256))
    status: Mapped[str] = mapped_column(String(32), default=ActionStatus.PLANNED.value, index=True)
    input_summary: Mapped[str] = mapped_column(Text, default="")
    arguments_json: Mapped[str] = mapped_column(Text, default="{}")
    result_summary: Mapped[str] = mapped_column(Text, default="")
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    trace_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    attempt: Mapped[int] = mapped_column(Integer, default=0)
    version: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class PlatformCheckpointRow(Base):
    __tablename__ = "platform_checkpoints"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    run_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True)
    step_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    checkpoint_ref: Mapped[str] = mapped_column(String(512), default="")
    state_json: Mapped[str] = mapped_column(Text, default="{}")
    version: Mapped[int] = mapped_column(Integer, default=0)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class PlatformApprovalRow(Base):
    __tablename__ = "platform_approvals"
    __table_args__ = (Index("ix_platform_approvals_tenant_status", "tenant_id", "status"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    action_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    run_id: Mapped[str] = mapped_column(String(64), index=True)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True)
    status: Mapped[str] = mapped_column(String(32), default="pending", index=True)
    request_json: Mapped[str] = mapped_column(Text, default="{}")
    decided_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class CapabilityRow(Base):
    __tablename__ = "platform_capabilities"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "capability_id", "version", name="uq_platform_capability_version"
        ),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: str(uuid4()))
    capability_id: Mapped[str] = mapped_column(String(256), index=True)
    version: Mapped[str] = mapped_column(String(64))
    tenant_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    provider: Mapped[str] = mapped_column(String(128))
    transport: Mapped[str] = mapped_column(String(32))
    manifest_json: Mapped[str] = mapped_column(Text)
    enabled: Mapped[bool] = mapped_column(default=True, index=True)
    health: Mapped[str] = mapped_column(String(32), default="healthy")
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class AgentDefinitionRow(Base):
    __tablename__ = "platform_agents"
    __table_args__ = (UniqueConstraint("tenant_id", "agent_id", name="uq_platform_agent"),)

    id: Mapped[str] = mapped_column(String(128), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True)
    agent_id: Mapped[str] = mapped_column(String(128), index=True)
    name: Mapped[str] = mapped_column(String(256))
    config_json: Mapped[str] = mapped_column(Text, default="{}")
    current_release_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class PolicyRow(Base):
    __tablename__ = "platform_policies"
    __table_args__ = (
        UniqueConstraint("tenant_id", "policy_id", "version", name="uq_platform_policy_version"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: str(uuid4()))
    tenant_id: Mapped[str] = mapped_column(String(64), index=True)
    policy_id: Mapped[str] = mapped_column(String(128), index=True)
    version: Mapped[str] = mapped_column(String(64))
    rules_json: Mapped[str] = mapped_column(Text, default="[]")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class ReleaseRow(Base):
    __tablename__ = "platform_releases"
    __table_args__ = (
        UniqueConstraint("tenant_id", "agent_id", "version", name="uq_platform_release_version"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True)
    agent_id: Mapped[str] = mapped_column(String(128), index=True)
    version: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(32), default="draft", index=True)
    snapshot_json: Mapped[str] = mapped_column(Text, default="{}")
    gate_json: Mapped[str] = mapped_column(Text, default="{}")
    rollout_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class TriggerRow(Base):
    __tablename__ = "platform_triggers"
    __table_args__ = (Index("ix_platform_triggers_tenant_enabled", "tenant_id", "enabled"),)

    id: Mapped[str] = mapped_column(String(128), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True)
    name: Mapped[str] = mapped_column(String(256))
    source: Mapped[str] = mapped_column(String(128))
    agent_release_id: Mapped[str] = mapped_column(String(128))
    capability_allowlist_json: Mapped[str] = mapped_column(Text, default="[]")
    resource_scope_json: Mapped[str] = mapped_column(Text, default="{}")
    budget_json: Mapped[str] = mapped_column(Text, default="{}")
    config_json: Mapped[str] = mapped_column(Text, default="{}")
    enabled: Mapped[bool] = mapped_column(default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class TriggerEventRow(Base):
    __tablename__ = "platform_trigger_events"
    __table_args__ = (
        UniqueConstraint("tenant_id", "source", "event_id", name="uq_platform_trigger_event"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: str(uuid4()))
    tenant_id: Mapped[str] = mapped_column(String(64), index=True)
    source: Mapped[str] = mapped_column(String(128), index=True)
    event_id: Mapped[str] = mapped_column(String(256))
    trigger_id: Mapped[str] = mapped_column(String(128))
    payload_json: Mapped[str] = mapped_column(Text, default="{}")
    status: Mapped[str] = mapped_column(String(32), default="accepted", index=True)
    run_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class AuditRecordRow(Base):
    __tablename__ = "platform_audit_records"
    __table_args__ = (Index("ix_platform_audit_tenant_created", "tenant_id", "created_at"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: str(uuid4()))
    tenant_id: Mapped[str] = mapped_column(String(64), index=True)
    run_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    action_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    event_type: Mapped[str] = mapped_column(String(64), index=True)
    actor_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    policy_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    summary_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


def _row(row: Any) -> dict[str, Any]:
    return {column.name: getattr(row, column.name) for column in row.__table__.columns}


class PlatformStore:
    """Small explicit store API; persistence details stay out of agent-core."""

    def __init__(self, db: Database) -> None:
        self.db = db

    async def create_run(
        self, data: PlatformRunCreate, *, run_id: str | None = None
    ) -> dict[str, Any]:
        now = _now()
        row = PlatformRunRow(
            id=run_id or str(uuid4()),
            tenant_id=data.tenant_id,
            principal_id=data.principal_id,
            agent_release_id=data.agent_release_id,
            trigger_source=data.trigger_source,
            trace_id=data.trace_id,
            budget_json=data.budget.model_dump_json(),
            release_snapshot_json=_json(data.release_snapshot),
            created_at=now,
            updated_at=now,
        )
        async with self.db.session() as session:
            existing = await session.get(PlatformRunRow, row.id)
            if existing is not None:
                if existing.tenant_id != data.tenant_id:
                    raise ValueError("run id belongs to another tenant")
                result = _row(existing)
                result["budget"] = _loads(existing.budget_json, {})
                result["release_snapshot"] = _loads(existing.release_snapshot_json, {})
                return result
            session.add(row)
            await session.commit()
            await session.refresh(row)
            result = _row(row)
            result["budget"] = data.budget.model_dump()
            result["release_snapshot"] = data.release_snapshot
            return result

    async def ensure_legacy(self, *, tenant_id: str = "legacy") -> None:
        """Create the compatibility Agent/Release used by old chat and run rows."""
        await self.upsert_agent(
            agent_id="legacy",
            tenant_id=tenant_id,
            name="Legacy Agent",
            config={"compatibility": True},
            current_release_id="legacy",
        )
        async with self.db.session() as session:
            if await session.get(ReleaseRow, "legacy") is None:
                now = _now()
                session.add(
                    ReleaseRow(
                        id="legacy",
                        tenant_id=tenant_id,
                        agent_id="legacy",
                        version="1",
                        status=ReleaseStatus.ACTIVE.value,
                        snapshot_json=_json({"legacy": True}),
                        gate_json=_json({"passed": True}),
                        rollout_json=_json({}),
                        created_at=now,
                        updated_at=now,
                    )
                )
                await session.commit()

    async def get_run(self, run_id: str, *, tenant_id: str | None = None) -> dict[str, Any] | None:
        async with self.db.session() as session:
            row = await session.get(PlatformRunRow, run_id)
            if row is None or (tenant_id is not None and row.tenant_id != tenant_id):
                return None
            result = _row(row)
            result["budget"] = _loads(row.budget_json, {})
            result["release_snapshot"] = _loads(row.release_snapshot_json, {})
            return result

    async def list_runs(
        self, *, tenant_id: str, status: str | None = None, limit: int = 100
    ) -> list[dict[str, Any]]:
        async with self.db.session() as session:
            stmt = (
                select(PlatformRunRow)
                .where(PlatformRunRow.tenant_id == tenant_id)
                .order_by(PlatformRunRow.created_at.desc())
                .limit(min(max(limit, 1), 500))
            )
            if status:
                stmt = stmt.where(PlatformRunRow.status == status)
            rows = (await session.execute(stmt)).scalars().all()
            return [
                {
                    **_row(row),
                    "budget": _loads(row.budget_json, {}),
                    "release_snapshot": _loads(row.release_snapshot_json, {}),
                }
                for row in rows
            ]

    async def list_recoverable_runs(
        self, *, tenant_id: str | None = None, limit: int = 100
    ) -> list[dict[str, Any]]:
        """Return non-terminal runs that a worker may resume after a restart."""
        recoverable = (
            RunStatus.QUEUED.value,
            RunStatus.RUNNING.value,
            RunStatus.WAITING_APPROVAL.value,
        )
        async with self.db.session() as session:
            stmt = (
                select(PlatformRunRow)
                .where(PlatformRunRow.status.in_(recoverable))
                .order_by(PlatformRunRow.updated_at.asc())
                .limit(min(max(limit, 1), 500))
            )
            if tenant_id is not None:
                stmt = stmt.where(PlatformRunRow.tenant_id == tenant_id)
            rows = (await session.execute(stmt)).scalars().all()
            return [
                {
                    **_row(row),
                    "budget": _loads(row.budget_json, {}),
                    "release_snapshot": _loads(row.release_snapshot_json, {}),
                }
                for row in rows
            ]

    async def update_run_status(
        self,
        run_id: str,
        status: RunStatus | str,
        *,
        expected_version: int | None = None,
        tenant_id: str | None = None,
        error_code: str | None = None,
        error_message: str | None = None,
    ) -> dict[str, Any] | None:
        value = status.value if isinstance(status, RunStatus) else str(status)
        async with self.db.session() as session:
            row = await session.get(PlatformRunRow, run_id)
            if row is None or (tenant_id is not None and row.tenant_id != tenant_id):
                return None
            if expected_version is not None and row.version != expected_version:
                return None
            if value not in RUN_TRANSITIONS.get(row.status, frozenset()):
                return None
            row.status, row.version, row.updated_at = value, row.version + 1, _now()
            row.error_code, row.error_message = error_code, error_message
            if value in {
                s.value
                for s in (
                    RunStatus.SUCCEEDED,
                    RunStatus.FAILED,
                    RunStatus.CANCELLED,
                    RunStatus.EXPIRED,
                )
            }:
                row.ended_at = row.updated_at
            await session.commit()
            await session.refresh(row)
            return _row(row)

    async def create_step(
        self,
        *,
        run_id: str,
        tenant_id: str,
        step_number: int,
        kind: str = "decision",
        input_summary: str = "",
    ) -> dict[str, Any]:
        row = PlatformStepRow(
            id=str(uuid4()),
            run_id=run_id,
            tenant_id=tenant_id,
            step_number=step_number,
            kind=kind,
            input_summary=input_summary[:4000],
        )
        async with self.db.session() as session:
            run = await session.get(PlatformRunRow, run_id)
            if run is None or run.tenant_id != tenant_id:
                raise ValueError("run not found for tenant")
            session.add(row)
            await session.commit()
            await session.refresh(row)
            return _row(row)

    async def get_step(self, step_id: str, *, tenant_id: str) -> dict[str, Any] | None:
        async with self.db.session() as session:
            row = await session.get(PlatformStepRow, step_id)
            if row is None or row.tenant_id != tenant_id:
                return None
            return _row(row)

    async def set_action_approval(
        self, action_id: str, approval_id: str, *, tenant_id: str
    ) -> dict[str, Any] | None:
        async with self.db.session() as session:
            row = await session.get(PlatformActionRow, action_id)
            if row is None or row.tenant_id != tenant_id:
                return None
            row.approval_id, row.version, row.updated_at = approval_id, row.version + 1, _now()
            await session.commit()
            await session.refresh(row)
            return _row(row)

    async def create_action(
        self,
        *,
        run_id: str,
        step_id: str,
        tenant_id: str,
        capability_id: str,
        capability_version: str,
        idempotency_key: str,
        input_summary: str = "",
        trace_id: str | None = None,
        policy_version: str | None = None,
        arguments: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        async with self.db.session() as session:
            step = await session.get(PlatformStepRow, step_id)
            run = await session.get(PlatformRunRow, run_id)
            if (
                run is None
                or run.tenant_id != tenant_id
                or step is None
                or step.run_id != run_id
                or step.tenant_id != tenant_id
            ):
                raise ValueError("step not found for tenant")
            existing = (
                await session.execute(
                    select(PlatformActionRow).where(
                        PlatformActionRow.run_id == run_id,
                        PlatformActionRow.step_id == step_id,
                        PlatformActionRow.idempotency_key == idempotency_key,
                    )
                )
            ).scalar_one_or_none()
            if existing is not None:
                if existing.tenant_id != tenant_id:
                    raise ValueError("action idempotency key belongs to another tenant")
                return _row(existing)
            row = PlatformActionRow(
                id=str(uuid4()),
                run_id=run_id,
                step_id=step_id,
                tenant_id=tenant_id,
                capability_id=capability_id,
                capability_version=capability_version,
                idempotency_key=idempotency_key,
                input_summary=input_summary[:4000],
                arguments_json=_json(arguments),
                trace_id=trace_id,
                policy_version=policy_version,
            )
            session.add(row)
            try:
                await session.commit()
            except IntegrityError:
                await session.rollback()
                existing = (
                    await session.execute(
                        select(PlatformActionRow).where(
                            PlatformActionRow.run_id == run_id,
                            PlatformActionRow.step_id == step_id,
                            PlatformActionRow.idempotency_key == idempotency_key,
                        )
                    )
                ).scalar_one()
                return _row(existing)
            await session.refresh(row)
            return _row(row)

    async def claim_action(
        self, action_id: str, *, expected_version: int = 0, tenant_id: str | None = None
    ) -> dict[str, Any] | None:
        async with self.db.session() as session:
            stmt = (
                update(PlatformActionRow)
                .where(
                    PlatformActionRow.id == action_id,
                    *([PlatformActionRow.tenant_id == tenant_id] if tenant_id else []),
                    PlatformActionRow.version == expected_version,
                    PlatformActionRow.status.in_(
                        [ActionStatus.PLANNED.value, ActionStatus.APPROVED.value]
                    ),
                )
                .values(
                    status=ActionStatus.EXECUTING.value,
                    version=expected_version + 1,
                    started_at=_now(),
                    updated_at=_now(),
                    attempt=PlatformActionRow.attempt + 1,
                )
            )
            result = await session.execute(stmt)
            if result.rowcount != 1:
                await session.rollback()
                return None
            await session.commit()
            row = await session.get(PlatformActionRow, action_id)
            return _row(row) if row else None

    async def update_action(
        self,
        action_id: str,
        *,
        status: ActionStatus | str,
        expected_version: int | None = None,
        result: InvokeResult | dict[str, Any] | None = None,
        error_code: str | None = None,
        error_message: str | None = None,
        tenant_id: str | None = None,
        approval_id: str | None = None,
    ) -> dict[str, Any] | None:
        value = status.value if isinstance(status, ActionStatus) else str(status)
        async with self.db.session() as session:
            row = await session.get(PlatformActionRow, action_id)
            if (
                row is None
                or (tenant_id is not None and row.tenant_id != tenant_id)
                or (expected_version is not None and row.version != expected_version)
            ):
                return None
            if value != row.status and value not in ACTION_TRANSITIONS.get(row.status, frozenset()):
                return None
            row.status, row.version, row.updated_at = value, row.version + 1, _now()
            if result is not None:
                payload = result.model_dump() if isinstance(result, InvokeResult) else result
                row.result_summary = _json(payload)[:8000]
            if approval_id is not None:
                row.approval_id = approval_id
            row.error_code, row.error_message = error_code, error_message
            if value in {
                ActionStatus.SUCCEEDED.value,
                ActionStatus.FAILED.value,
                ActionStatus.DENIED.value,
                ActionStatus.CANCELLED.value,
            }:
                row.ended_at = row.updated_at
            await session.commit()
            await session.refresh(row)
            result_row = _row(row)
            result_row["arguments"] = _loads(row.arguments_json, {})
            result_row["result"] = _loads(row.result_summary, {})
            return result_row

    async def budget_allows_action(self, run_id: str, *, tenant_id: str) -> bool:
        """Check hard action/elapsed-time limits before creating an external action."""
        async with self.db.session() as session:
            run = await session.get(PlatformRunRow, run_id)
            if run is None or run.tenant_id != tenant_id:
                return False
            if run.status in {
                RunStatus.SUCCEEDED.value,
                RunStatus.FAILED.value,
                RunStatus.CANCELLED.value,
                RunStatus.EXPIRED.value,
            }:
                return False
            budget = _loads(run.budget_json, {})
            action_count = (
                await session.execute(
                    select(PlatformActionRow.id).where(
                        PlatformActionRow.run_id == run_id,
                        PlatformActionRow.tenant_id == tenant_id,
                    )
                )
            ).all()
            if len(action_count) >= int(budget.get("max_steps", 100)):
                return False
            duration = _age_seconds(run.created_at)
            return duration <= float(budget.get("max_duration_seconds", 3600))

    async def cancel_run(self, run_id: str, *, tenant_id: str) -> dict[str, Any] | None:
        return await self.update_run_status(
            run_id, RunStatus.CANCELLED, tenant_id=tenant_id, error_code="cancelled"
        )

    async def save_checkpoint(
        self,
        *,
        run_id: str,
        tenant_id: str,
        state: dict[str, Any],
        step_id: str | None = None,
        checkpoint_ref: str = "",
    ) -> dict[str, Any]:
        async with self.db.session() as session:
            row = (
                await session.execute(
                    select(PlatformCheckpointRow).where(
                        PlatformCheckpointRow.run_id == run_id,
                        PlatformCheckpointRow.tenant_id == tenant_id,
                    )
                )
            ).scalar_one_or_none()
            if row is None:
                row = PlatformCheckpointRow(id=str(uuid4()), run_id=run_id, tenant_id=tenant_id)
                session.add(row)
            row.step_id, row.checkpoint_ref, row.state_json = step_id, checkpoint_ref, _json(state)
            row.version, row.updated_at = int(row.version or 0) + 1, _now()
            await session.commit()
            await session.refresh(row)
            result = _row(row)
            result["state"] = _loads(row.state_json, {})
            return result

    async def get_checkpoint(self, run_id: str, *, tenant_id: str) -> dict[str, Any] | None:
        async with self.db.session() as session:
            row = (
                await session.execute(
                    select(PlatformCheckpointRow).where(
                        PlatformCheckpointRow.run_id == run_id,
                        PlatformCheckpointRow.tenant_id == tenant_id,
                    )
                )
            ).scalar_one_or_none()
            if row is None:
                return None
            result = _row(row)
            result["state"] = _loads(row.state_json, {})
            return result

    async def list_actions(
        self, *, tenant_id: str, run_id: str | None = None, status: str | None = None
    ) -> list[dict[str, Any]]:
        async with self.db.session() as session:
            stmt = (
                select(PlatformActionRow)
                .where(PlatformActionRow.tenant_id == tenant_id)
                .order_by(PlatformActionRow.created_at.desc())
            )
            if run_id:
                stmt = stmt.where(PlatformActionRow.run_id == run_id)
            if status:
                stmt = stmt.where(PlatformActionRow.status == status)
            return [_row(r) for r in (await session.execute(stmt)).scalars().all()]

    async def get_action(
        self, action_id: str, *, tenant_id: str | None = None
    ) -> dict[str, Any] | None:
        async with self.db.session() as session:
            row = await session.get(PlatformActionRow, action_id)
            if row is None or (tenant_id is not None and row.tenant_id != tenant_id):
                return None
            result = _row(row)
            result["arguments"] = _loads(row.arguments_json, {})
            result["result"] = _loads(row.result_summary, {})
            return result

    async def upsert_capability(
        self, manifest: CapabilityManifest, *, tenant_id: str | None = None
    ) -> dict[str, Any]:
        async with self.db.session() as session:
            row = (
                await session.execute(
                    select(CapabilityRow).where(
                        CapabilityRow.capability_id == manifest.id,
                        CapabilityRow.version == manifest.version,
                        CapabilityRow.tenant_id == tenant_id,
                    )
                )
            ).scalar_one_or_none()
            if row is None:
                row = CapabilityRow(
                    capability_id=manifest.id,
                    version=manifest.version,
                    tenant_id=tenant_id,
                    provider=manifest.provider,
                    transport=manifest.transport.value,
                    manifest_json=manifest.model_dump_json(),
                    enabled=manifest.enabled,
                )
                session.add(row)
            else:
                row.provider, row.transport = manifest.provider, manifest.transport.value
                row.manifest_json, row.enabled, row.updated_at = (
                    manifest.model_dump_json(),
                    manifest.enabled,
                    _now(),
                )
            await session.commit()
            await session.refresh(row)
            result = _row(row)
            result["manifest"] = _loads(row.manifest_json, {})
            return result

    async def list_capabilities(
        self, *, tenant_id: str | None = None, include_disabled: bool = True
    ) -> list[dict[str, Any]]:
        async with self.db.session() as session:
            stmt = select(CapabilityRow).order_by(
                CapabilityRow.capability_id.asc(), CapabilityRow.version.asc()
            )
            if tenant_id is not None:
                stmt = stmt.where(
                    (CapabilityRow.tenant_id == tenant_id) | (CapabilityRow.tenant_id.is_(None))
                )
            if not include_disabled:
                stmt = stmt.where(CapabilityRow.enabled.is_(True))
            rows = (await session.execute(stmt)).scalars().all()
            return [{**_row(row), "manifest": _loads(row.manifest_json, {})} for row in rows]

    async def set_capability_health(
        self,
        capability_id: str,
        *,
        version: str | None = None,
        tenant_id: str | None = None,
        health: str,
        error: str | None = None,
    ) -> bool:
        async with self.db.session() as session:
            stmt = select(CapabilityRow).where(CapabilityRow.capability_id == capability_id)
            if version is not None:
                stmt = stmt.where(CapabilityRow.version == version)
            if tenant_id is not None:
                stmt = stmt.where(CapabilityRow.tenant_id == tenant_id)
            row = (await session.execute(stmt)).scalars().first()
            if row is None:
                return False
            row.health, row.last_error, row.updated_at = health, error, _now()
            await session.commit()
            return True

    async def set_capability_enabled(
        self,
        capability_id: str,
        *,
        version: str | None = None,
        tenant_id: str | None = None,
        enabled: bool,
    ) -> bool:
        async with self.db.session() as session:
            stmt = select(CapabilityRow).where(CapabilityRow.capability_id == capability_id)
            if version is not None:
                stmt = stmt.where(CapabilityRow.version == version)
            if tenant_id is not None:
                stmt = stmt.where(CapabilityRow.tenant_id == tenant_id)
            row = (await session.execute(stmt)).scalars().first()
            if row is None:
                return False
            row.enabled, row.updated_at = enabled, _now()
            await session.commit()
            return True

    async def upsert_agent(
        self,
        *,
        agent_id: str,
        tenant_id: str,
        name: str,
        config: dict[str, Any],
        current_release_id: str | None = None,
    ) -> dict[str, Any]:
        async with self.db.session() as session:
            row = (
                await session.execute(
                    select(AgentDefinitionRow).where(
                        AgentDefinitionRow.tenant_id == tenant_id,
                        AgentDefinitionRow.agent_id == agent_id,
                    )
                )
            ).scalar_one_or_none()
            if row is None:
                row = AgentDefinitionRow(
                    id=str(uuid4()),
                    agent_id=agent_id,
                    tenant_id=tenant_id,
                    name=name,
                    config_json=_json(config),
                    current_release_id=current_release_id,
                )
                session.add(row)
            else:
                row.name, row.config_json, row.current_release_id, row.updated_at = (
                    name,
                    _json(config),
                    current_release_id or row.current_release_id,
                    _now(),
                )
            await session.commit()
            await session.refresh(row)
            return {**_row(row), "config": _loads(row.config_json, {})}

    async def list_agents(self, *, tenant_id: str) -> list[dict[str, Any]]:
        async with self.db.session() as session:
            rows = (
                (
                    await session.execute(
                        select(AgentDefinitionRow)
                        .where(AgentDefinitionRow.tenant_id == tenant_id)
                        .order_by(AgentDefinitionRow.agent_id)
                    )
                )
                .scalars()
                .all()
            )
            return [{**_row(row), "config": _loads(row.config_json, {})} for row in rows]

    async def create_agent_with_release(
        self,
        *,
        tenant_id: str,
        agent_id: str,
        name: str,
        version: str,
        snapshot: dict[str, Any],
    ) -> dict[str, Any]:
        """Create the definition and its first draft release in one transaction."""
        now = _now()
        async with self.db.session() as session:
            existing = (
                await session.execute(
                    select(AgentDefinitionRow).where(
                        AgentDefinitionRow.tenant_id == tenant_id,
                        AgentDefinitionRow.agent_id == agent_id,
                    )
                )
            ).scalar_one_or_none()
            if existing is not None:
                raise ValueError("agent already exists for tenant")
            agent = AgentDefinitionRow(
                id=str(uuid4()),
                tenant_id=tenant_id,
                agent_id=agent_id,
                name=name,
                config_json=_json({}),
            )
            release = ReleaseRow(
                id=str(uuid4()),
                tenant_id=tenant_id,
                agent_id=agent_id,
                version=version,
                status=ReleaseStatus.DRAFT.value,
                snapshot_json=_json(snapshot),
                gate_json=_json({}),
                rollout_json=_json({}),
                created_at=now,
                updated_at=now,
            )
            session.add_all([agent, release])
            await session.commit()
            await session.refresh(agent)
            await session.refresh(release)
            return {
                "agent": {**_row(agent), "config": {}},
                "release": {
                    **_row(release),
                    "snapshot": snapshot,
                    "gate": {},
                    "rollout": {},
                },
            }

    async def list_releases(
        self, *, tenant_id: str, agent_id: str | None = None
    ) -> list[dict[str, Any]]:
        async with self.db.session() as session:
            stmt = (
                select(ReleaseRow)
                .where(ReleaseRow.tenant_id == tenant_id)
                .order_by(ReleaseRow.created_at.desc())
            )
            if agent_id:
                stmt = stmt.where(ReleaseRow.agent_id == agent_id)
            rows = (await session.execute(stmt)).scalars().all()
            return [
                {
                    **_row(row),
                    "snapshot": _loads(row.snapshot_json, {}),
                    "gate": _loads(row.gate_json, {}),
                    "rollout": _loads(row.rollout_json, {}),
                }
                for row in rows
            ]

    async def get_release(self, release_id: str, *, tenant_id: str) -> dict[str, Any] | None:
        async with self.db.session() as session:
            row = await session.get(ReleaseRow, release_id)
            if row is None or row.tenant_id != tenant_id:
                return None
            return {
                **_row(row),
                "snapshot": _loads(row.snapshot_json, {}),
                "gate": _loads(row.gate_json, {}),
                "rollout": _loads(row.rollout_json, {}),
            }

    async def list_triggers(self, *, tenant_id: str) -> list[dict[str, Any]]:
        async with self.db.session() as session:
            rows = (
                (
                    await session.execute(
                        select(TriggerRow)
                        .where(TriggerRow.tenant_id == tenant_id)
                        .order_by(TriggerRow.created_at.desc())
                    )
                )
                .scalars()
                .all()
            )
            return [
                {
                    **_row(row),
                    "capability_allowlist": _loads(row.capability_allowlist_json, []),
                    "resource_scope": _loads(row.resource_scope_json, {}),
                    "budget": _loads(row.budget_json, {}),
                    "config": _loads(row.config_json, {}),
                }
                for row in rows
            ]

    async def get_trigger(self, trigger_id: str, *, tenant_id: str) -> dict[str, Any] | None:
        async with self.db.session() as session:
            row = await session.get(TriggerRow, trigger_id)
            if row is None or row.tenant_id != tenant_id:
                return None
            return {
                **_row(row),
                "capability_allowlist": _loads(row.capability_allowlist_json, []),
                "resource_scope": _loads(row.resource_scope_json, {}),
                "budget": _loads(row.budget_json, {}),
                "config": _loads(row.config_json, {}),
            }

    async def set_trigger_enabled(
        self, trigger_id: str, *, tenant_id: str, enabled: bool
    ) -> dict[str, Any] | None:
        async with self.db.session() as session:
            row = await session.get(TriggerRow, trigger_id)
            if row is None or row.tenant_id != tenant_id:
                return None
            row.enabled = enabled
            await session.commit()
            await session.refresh(row)
            return _row(row)

    async def create_policy(
        self, *, tenant_id: str, policy_id: str, version: str, rules: list[dict[str, Any]]
    ) -> dict[str, Any]:
        row = PolicyRow(
            tenant_id=tenant_id, policy_id=policy_id, version=version, rules_json=_json(rules)
        )
        async with self.db.session() as session:
            session.add(row)
            await session.commit()
            await session.refresh(row)
            result = _row(row)
            result["rules"] = rules
            return result

    async def create_release(
        self,
        *,
        release_id: str,
        tenant_id: str,
        agent_id: str,
        version: str,
        snapshot: dict[str, Any],
        gate: dict[str, Any] | None = None,
        rollout: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if not release_id or not agent_id or not version:
            raise ValueError("release id, agent id and version are required")
        row = ReleaseRow(
            id=release_id,
            tenant_id=tenant_id,
            agent_id=agent_id,
            version=version,
            snapshot_json=_json(snapshot),
            gate_json=_json(gate),
            rollout_json=_json(rollout),
        )
        async with self.db.session() as session:
            agent = (
                await session.execute(
                    select(AgentDefinitionRow).where(
                        AgentDefinitionRow.tenant_id == tenant_id,
                        AgentDefinitionRow.agent_id == agent_id,
                    )
                )
            ).scalar_one_or_none()
            if agent is None:
                raise ValueError("agent not found for tenant")
            session.add(row)
            await session.commit()
            await session.refresh(row)
            return {**_row(row), "snapshot": snapshot, "gate": gate or {}, "rollout": rollout or {}}

    async def update_release_gate(
        self,
        release_id: str,
        *,
        tenant_id: str,
        gate: dict[str, Any],
    ) -> dict[str, Any] | None:
        async with self.db.session() as session:
            row = await session.get(ReleaseRow, release_id)
            if row is None or row.tenant_id != tenant_id:
                return None
            if row.status not in {
                ReleaseStatus.DRAFT.value,
                ReleaseStatus.EVALUATING.value,
                ReleaseStatus.STAGED.value,
            }:
                return None
            row.gate_json, row.updated_at = _json(gate), _now()
            await session.commit()
            await session.refresh(row)
            return {**_row(row), "snapshot": _loads(row.snapshot_json, {}), "gate": gate}

    async def update_release_rollout(
        self,
        release_id: str,
        *,
        tenant_id: str,
        rollout: dict[str, Any],
    ) -> dict[str, Any] | None:
        async with self.db.session() as session:
            row = await session.get(ReleaseRow, release_id)
            if row is None or row.tenant_id != tenant_id:
                return None
            if row.status not in {ReleaseStatus.STAGED.value, ReleaseStatus.ACTIVE.value}:
                return None
            row.rollout_json, row.updated_at = _json(rollout), _now()
            await session.commit()
            await session.refresh(row)
            return {
                **_row(row),
                "snapshot": _loads(row.snapshot_json, {}),
                "gate": _loads(row.gate_json, {}),
                "rollout": rollout,
            }

    async def transition_release(
        self,
        release_id: str,
        target: ReleaseStatus | str,
        *,
        tenant_id: str,
        gate_passed: bool = False,
    ) -> dict[str, Any] | None:
        target_value = target.value if isinstance(target, ReleaseStatus) else str(target)
        allowed = {
            "draft": {"evaluating"},
            "evaluating": {"staged", "draft"},
            "staged": {"active", "draft"},
            "active": {"rolled_back", "deprecated"},
            "rolled_back": {"staged", "active"},
            "deprecated": set(),
        }
        async with self.db.session() as session:
            row = await session.get(ReleaseRow, release_id)
            if (
                row is None
                or row.tenant_id != tenant_id
                or target_value not in allowed.get(row.status, set())
            ):
                return None
            if (
                target_value == "active"
                and not gate_passed
                and not _loads(row.gate_json, {}).get("passed", False)
            ):
                return None
            previous_status = row.status
            row.status, row.updated_at = target_value, _now()
            agent = (
                await session.execute(
                    select(AgentDefinitionRow).where(
                        AgentDefinitionRow.tenant_id == tenant_id,
                        AgentDefinitionRow.agent_id == row.agent_id,
                    )
                )
            ).scalar_one_or_none()
            if agent is not None and target_value == ReleaseStatus.ACTIVE.value:
                agent.current_release_id = row.id
                agent.updated_at = _now()
            elif (
                agent is not None
                and previous_status == ReleaseStatus.ACTIVE.value
                and agent.current_release_id == row.id
            ):
                agent.current_release_id = None
                agent.updated_at = _now()
            await session.commit()
            await session.refresh(row)
            return {
                **_row(row),
                "snapshot": _loads(row.snapshot_json, {}),
                "gate": _loads(row.gate_json, {}),
                "rollout": _loads(row.rollout_json, {}),
            }

    async def select_release(
        self, *, tenant_id: str, agent_id: str, principal_id: str
    ) -> dict[str, Any] | None:
        """Return the rollout-matched active release, preserving release snapshots."""
        def matches(rollout: dict[str, Any]) -> bool:
            tenants = {str(value) for value in rollout.get("tenant_ids") or []}
            principals = {str(value) for value in rollout.get("principal_ids") or []}
            if tenant_id in tenants or principal_id in principals:
                return True
            percentage = float(rollout.get("percentage") or 0)
            digest = int(
                hashlib.sha256(f"{tenant_id}:{principal_id}".encode()).hexdigest()[:8], 16
            ) % 100
            return percentage > 0 and digest < percentage

        releases = await self.list_releases(tenant_id=tenant_id, agent_id=agent_id)
        active = [item for item in releases if item["status"] == ReleaseStatus.ACTIVE.value]
        if not active:
            return None
        matched = [item for item in active if matches(item.get("rollout") or {})]
        if matched:
            return matched[0]
        unscoped = [
            item
            for item in active
            if not any(
                item.get("rollout", {}).get(key)
                for key in ("tenant_ids", "principal_ids", "percentage")
            )
        ]
        return unscoped[0] if unscoped else None

    async def create_trigger(
        self,
        *,
        trigger_id: str,
        tenant_id: str,
        name: str,
        source: str,
        agent_release_id: str,
        capability_allowlist: list[str],
        resource_scope: dict[str, Any] | None = None,
        budget: dict[str, Any] | None = None,
        config: dict[str, Any] | None = None,
        enabled: bool = True,
    ) -> dict[str, Any]:
        release = await self.get_release(agent_release_id, tenant_id=tenant_id)
        if release is None:
            raise ValueError("agent release not found for tenant")
        row = TriggerRow(
            id=trigger_id,
            tenant_id=tenant_id,
            name=name,
            source=source,
            agent_release_id=agent_release_id,
            capability_allowlist_json=_json(capability_allowlist),
            resource_scope_json=_json(resource_scope),
            budget_json=_json(budget),
            config_json=_json(config),
            enabled=enabled,
        )
        async with self.db.session() as session:
            session.add(row)
            await session.commit()
            await session.refresh(row)
            return {
                **_row(row),
                "capability_allowlist": capability_allowlist,
                "resource_scope": resource_scope or {},
                "budget": budget or {},
                "config": config or {},
            }

    async def accept_trigger_event(
        self,
        *,
        tenant_id: str,
        source: str,
        event_id: str,
        trigger_id: str,
        payload: dict[str, Any],
        run_id: str | None = None,
    ) -> dict[str, Any]:
        async with self.db.session() as session:
            row = (
                await session.execute(
                    select(TriggerEventRow).where(
                        TriggerEventRow.tenant_id == tenant_id,
                        TriggerEventRow.source == source,
                        TriggerEventRow.event_id == event_id,
                    )
                )
            ).scalar_one_or_none()
            if row is None:
                row = TriggerEventRow(
                    tenant_id=tenant_id,
                    source=source,
                    event_id=event_id,
                    trigger_id=trigger_id,
                    payload_json=_json(payload),
                    run_id=run_id,
                )
                session.add(row)
                try:
                    await session.commit()
                    await session.refresh(row)
                    duplicate = False
                except IntegrityError:
                    await session.rollback()
                    row = (
                        await session.execute(
                            select(TriggerEventRow).where(
                                TriggerEventRow.tenant_id == tenant_id,
                                TriggerEventRow.source == source,
                                TriggerEventRow.event_id == event_id,
                            )
                        )
                    ).scalar_one()
                    duplicate = True
            else:
                duplicate = True
                if run_id and row.run_id is None:
                    row.run_id = run_id
                    await session.commit()
                    await session.refresh(row)
            return {**_row(row), "payload": _loads(row.payload_json, {}), "duplicate": duplicate}

    async def create_approval(
        self, *, action_id: str, run_id: str, tenant_id: str, request: dict[str, Any]
    ) -> dict[str, Any]:
        async with self.db.session() as session:
            row = (
                await session.execute(
                    select(PlatformApprovalRow).where(PlatformApprovalRow.action_id == action_id)
                )
            ).scalar_one_or_none()
            if row is None:
                row = PlatformApprovalRow(
                    id=str(uuid4()),
                    action_id=action_id,
                    run_id=run_id,
                    tenant_id=tenant_id,
                    request_json=_json(request),
                )
                session.add(row)
                await session.commit()
                await session.refresh(row)
            result = _row(row)
            result["request"] = _loads(row.request_json, {})
            return result

    async def decide_approval(
        self, approval_id: str, *, tenant_id: str, approved: bool, decided_by: str
    ) -> dict[str, Any] | None:
        async with self.db.session() as session:
            row = await session.get(PlatformApprovalRow, approval_id)
            if row is None or row.tenant_id != tenant_id or row.status != "pending":
                return None
            row.status, row.decided_by, row.decided_at = (
                ("approved" if approved else "rejected"),
                decided_by,
                _now(),
            )
            await session.commit()
            await session.refresh(row)
            result = _row(row)
            result["request"] = _loads(row.request_json, {})
            return result

    async def list_audit(
        self, *, tenant_id: str, run_id: str | None = None, action_id: str | None = None
    ) -> list[dict[str, Any]]:
        async with self.db.session() as session:
            stmt = (
                select(AuditRecordRow)
                .where(AuditRecordRow.tenant_id == tenant_id)
                .order_by(AuditRecordRow.created_at.desc())
            )
            if run_id:
                stmt = stmt.where(AuditRecordRow.run_id == run_id)
            if action_id:
                stmt = stmt.where(AuditRecordRow.action_id == action_id)
            rows = (await session.execute(stmt)).scalars().all()
            return [{**_row(row), "summary": _loads(row.summary_json, {})} for row in rows]

    async def audit(
        self,
        *,
        tenant_id: str,
        event_type: str,
        summary: dict[str, Any],
        run_id: str | None = None,
        action_id: str | None = None,
        actor_id: str | None = None,
        policy_version: str | None = None,
    ) -> dict[str, Any]:
        row = AuditRecordRow(
            tenant_id=tenant_id,
            event_type=event_type,
            summary_json=_json(summary),
            run_id=run_id,
            action_id=action_id,
            actor_id=actor_id,
            policy_version=policy_version,
        )
        async with self.db.session() as session:
            session.add(row)
            await session.commit()
            await session.refresh(row)
            result = _row(row)
            result["summary"] = _loads(row.summary_json, {})
            return result


RunStore = PlatformStore
