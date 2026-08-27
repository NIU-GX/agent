"""Platform contracts shared by the execution, control and provider layers."""

from __future__ import annotations

from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class PlatformEnum(str, Enum):
    """String enums serialize consistently across Python and JSON clients."""


class RunStatus(PlatformEnum):
    QUEUED = "queued"
    RUNNING = "running"
    WAITING_APPROVAL = "waiting_approval"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"
    EXPIRED = "expired"


class StepStatus(PlatformEnum):
    PENDING = "pending"
    RUNNING = "running"
    WAITING_APPROVAL = "waiting_approval"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class ActionStatus(PlatformEnum):
    PLANNED = "planned"
    AWAITING_APPROVAL = "awaiting_approval"
    APPROVED = "approved"
    EXECUTING = "executing"
    VERIFYING = "verifying"
    UNKNOWN = "unknown"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    DENIED = "denied"
    CANCELLED = "cancelled"


class Decision(PlatformEnum):
    ALLOW = "allow"
    ASK = "ask"
    DENY = "deny"


class RiskLevel(PlatformEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class Transport(PlatformEnum):
    INPROCESS = "inprocess"
    HTTP = "http"
    SDK = "sdk"
    GRPC = "grpc"
    MCP = "mcp"
    MQ = "mq"


class ReleaseStatus(PlatformEnum):
    DRAFT = "draft"
    EVALUATING = "evaluating"
    STAGED = "staged"
    ACTIVE = "active"
    ROLLED_BACK = "rolled_back"
    DEPRECATED = "deprecated"


class TriggerType(PlatformEnum):
    WEBHOOK = "webhook"
    MESSAGE = "message"
    SCHEDULE = "schedule"


class PlatformErrorCode(PlatformEnum):
    INVALID_INPUT = "invalid_input"
    CAPABILITY_NOT_AUTHORIZED = "capability_not_authorized"
    CAPABILITY_LOCKED = "capability_locked"
    CAPABILITY_DISABLED = "capability_disabled"
    PROVIDER_UNAVAILABLE = "provider_unavailable"
    POLICY_DENIED = "policy_denied"
    APPROVAL_REQUIRED = "approval_required"
    RESOURCE_OUT_OF_SCOPE = "resource_out_of_scope"
    BUDGET_EXCEEDED = "budget_exceeded"
    IDEMPOTENCY_CONFLICT = "idempotency_conflict"
    VERSION_CONFLICT = "version_conflict"
    TIMEOUT_UNKNOWN = "timeout_unknown"
    INVALID_STATE = "invalid_state"
    SECRET_UNAVAILABLE = "secret_unavailable"


RUN_TRANSITIONS: dict[str, frozenset[str]] = {
    "queued": frozenset({"running", "cancelled", "expired"}),
    "running": frozenset({"waiting_approval", "succeeded", "failed", "cancelled", "expired"}),
    "waiting_approval": frozenset({"running", "failed", "cancelled", "expired"}),
}

ACTION_TRANSITIONS: dict[str, frozenset[str]] = {
    "planned": frozenset({"awaiting_approval", "approved", "denied", "cancelled"}),
    "awaiting_approval": frozenset({"approved", "denied", "cancelled"}),
    "approved": frozenset({"executing", "cancelled"}),
    "executing": frozenset({"verifying", "unknown", "succeeded", "failed", "cancelled"}),
    "unknown": frozenset({"verifying", "executing", "failed", "succeeded"}),
    "verifying": frozenset({"succeeded", "failed", "unknown"}),
}


class VersionRef(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(..., min_length=1, max_length=128)
    version: str = Field(..., min_length=1, max_length=64)


class Budget(BaseModel):
    model_config = ConfigDict(extra="forbid")

    max_steps: int = Field(default=100, ge=1)
    max_duration_seconds: float = Field(default=3600, gt=0)
    max_cost_usd: float = Field(default=10, ge=0)


class CapabilityManifest(BaseModel):
    """Provider-neutral capability description visible to an Agent."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(..., min_length=1, max_length=256, pattern=r"^[A-Za-z0-9_.:-]+$")
    version: str = Field(default="1", min_length=1, max_length=64)
    description: str = ""
    input_schema: dict[str, Any] = Field(default_factory=lambda: {"type": "object"})
    output_schema: dict[str, Any] = Field(default_factory=lambda: {"type": "object"})
    risk_level: RiskLevel
    permissions: list[str] = Field(default_factory=list)
    resource_selector: str | None = None
    side_effect: bool = False
    verification: str | None = None
    transport: Transport = Transport.INPROCESS
    provider: str = Field(default="builtin", min_length=1, max_length=128)
    enabled: bool = True


class InvokeResult(BaseModel):
    model_config = ConfigDict(extra="allow")

    ok: bool
    data: Any = None
    error_code: str | None = None
    hint: str | None = None
    request_id: str | None = None
    redacted: bool = False


class PolicyInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tenant_id: str
    principal_id: str
    agent_id: str | None = None
    capability_id: str
    operation: str
    resource: str | None = None
    environment: str = "production"
    risk_level: RiskLevel = RiskLevel.LOW
    side_effect: bool = False
    target_tenant_id: str | None = None


class PolicyDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Decision
    policy_id: str | None = None
    policy_version: str | None = None
    reason: str = ""


class PlatformRunCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tenant_id: str
    principal_id: str
    agent_release_id: str
    trigger_source: str = "chat"
    trace_id: str | None = None
    budget: Budget = Field(default_factory=Budget)
    release_snapshot: dict[str, Any] = Field(default_factory=dict)
