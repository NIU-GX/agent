"""Provider-neutral execution primitives for the Agent platform."""

from agent_core.platform.broker import (
    CallableCapabilityProvider,
    CapabilityBroker,
    CapabilityProvider,
    ToolRegistryProvider,
)
from agent_core.platform.executor import ActionExecutor
from agent_core.platform.fake import FakeServiceProvider
from agent_core.platform.governance import (
    EnvSecretProvider,
    PolicyDecisionPoint,
    PolicyRule,
    redact,
)
from agent_core.platform.lifecycle import (
    ReplayProvider,
    compare_metrics,
    evaluation_metrics,
    gate_report,
    release_gate_from_evaluations,
    replay_actions,
    rollout_matches,
)
from agent_core.platform.observability import PlatformMetrics
from agent_core.platform.recovery import RecoveryCoordinator
from agent_core.platform.service import ServiceAdapterProvider, ServiceClient
from agent_core.platform.state import InvalidTransition, transition_action, transition_run
from agent_core.platform.triggers import (
    InMemoryTriggerQueue,
    RabbitMQTriggerConsumer,
    RabbitMQTriggerDispatcher,
    TriggerRuntime,
    TriggerValidationError,
)

__all__ = [
    "ActionExecutor",
    "CallableCapabilityProvider",
    "CapabilityBroker",
    "CapabilityProvider",
    "EnvSecretProvider",
    "FakeServiceProvider",
    "InMemoryTriggerQueue",
    "InvalidTransition",
    "PlatformMetrics",
    "PolicyDecisionPoint",
    "PolicyRule",
    "RabbitMQTriggerConsumer",
    "RabbitMQTriggerDispatcher",
    "RecoveryCoordinator",
    "ReplayProvider",
    "ServiceAdapterProvider",
    "ServiceClient",
    "ToolRegistryProvider",
    "TriggerRuntime",
    "TriggerValidationError",
    "compare_metrics",
    "evaluation_metrics",
    "gate_report",
    "redact",
    "release_gate_from_evaluations",
    "replay_actions",
    "rollout_matches",
    "transition_action",
    "transition_run",
]
