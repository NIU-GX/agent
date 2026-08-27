"""Policy, secret and redaction boundaries. This module has no provider imports."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any, Protocol

from shared.platform import Decision, PolicyDecision, PolicyInput, RiskLevel

SENSITIVE_KEYS = frozenset(
    {"authorization", "cookie", "password", "secret", "token", "api_key", "access_token"}
)


def redact(value: Any) -> Any:
    """Recursively remove credential-like values before logging or returning data."""
    if isinstance(value, dict):
        return {
            key: (
                "[REDACTED]"
                if str(key).lower().replace("-", "_") in SENSITIVE_KEYS
                or any(
                    part in str(key).lower()
                    for part in ("token", "secret", "password", "authorization", "cookie")
                )
                else redact(item)
            )
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [redact(item) for item in value]
    if isinstance(value, tuple):
        return tuple(redact(item) for item in value)
    return value


class SecretProvider(Protocol):
    def resolve(self, reference: str) -> str: ...


class EnvSecretProvider:
    """First-party reference provider; secret values never appear in its return metadata."""

    def resolve(self, reference: str) -> str:
        if not reference.startswith("env:"):
            raise KeyError("unsupported secret reference")
        name = reference[4:].strip()
        if not name:
            raise KeyError("empty secret reference")
        value = os.environ.get(name)
        if not value:
            raise KeyError(f"secret not configured: {name}")
        return value


@dataclass(frozen=True)
class PolicyRule:
    decision: Decision
    capability_id: str = "*"
    operation: str = "*"
    principal_id: str = "*"
    agent_id: str = "*"
    resource_prefix: str | None = None
    environment: str = "*"
    risk_levels: frozenset[str] = field(default_factory=frozenset)
    policy_id: str = "default"
    version: str = "1"

    def matches(self, request: PolicyInput) -> bool:
        values = (
            (self.capability_id, request.capability_id),
            (self.operation, request.operation),
            (self.principal_id, request.principal_id),
            (self.agent_id, request.agent_id or ""),
            (self.environment, request.environment),
        )
        if any(expected != "*" and expected != actual for expected, actual in values):
            return False
        if self.resource_prefix is not None and not (request.resource or "").startswith(
            self.resource_prefix
        ):
            return False
        return not self.risk_levels or request.risk_level.value in self.risk_levels


class PolicyDecisionPoint:
    def __init__(
        self, rules: list[PolicyRule] | None = None, *, default_read: Decision = Decision.ALLOW
    ) -> None:
        self.rules = list(rules or [])
        self.default_read = default_read

    def evaluate(self, request: PolicyInput) -> PolicyDecision:
        for rule in self.rules:
            if rule.matches(request):
                return PolicyDecision(
                    decision=rule.decision,
                    policy_id=rule.policy_id,
                    policy_version=rule.version,
                    reason=f"matched {rule.policy_id}@{rule.version}",
                )
        if request.side_effect or request.risk_level in {RiskLevel.HIGH, RiskLevel.CRITICAL}:
            return PolicyDecision(
                decision=Decision.DENY, reason="unmatched side-effect policy defaults to deny"
            )
        return PolicyDecision(decision=self.default_read, reason="default read policy")
