"""Capability discovery and execution broker."""

from __future__ import annotations

from typing import Any, Protocol

from jsonschema import ValidationError, validate
from shared.platform import (
    CapabilityManifest,
    Decision,
    InvokeResult,
    PlatformErrorCode,
    PolicyInput,
)

from agent_core.platform.governance import PolicyDecisionPoint, redact


class CapabilityProvider(Protocol):
    manifest: CapabilityManifest

    async def invoke(
        self, arguments: dict[str, Any], *, context: dict[str, Any]
    ) -> InvokeResult: ...


class CapabilityBroker:
    def __init__(self, *, policy: PolicyDecisionPoint | None = None) -> None:
        self.policy = policy or PolicyDecisionPoint()
        self._providers: dict[str, CapabilityProvider] = {}
        self._provider_versions: dict[tuple[str, str], CapabilityProvider] = {}
        self._allowlists: dict[str, set[str]] = {}
        self._unlocked: dict[str, set[str]] = {}

    def register(self, provider: CapabilityProvider) -> None:
        manifest = provider.manifest
        if manifest.side_effect and (not manifest.permissions or not manifest.risk_level):
            raise ValueError("side-effect capability requires risk and permissions")
        self._providers[manifest.id] = provider
        self._provider_versions[(manifest.id, manifest.version)] = provider

    def register_tool_registry(
        self, registry: Any, *, side_effect_names: set[str] | None = None
    ) -> list[str]:
        """Register existing ToolRegistry entries without bypassing Broker checks."""
        names: list[str] = []
        for item in registry.admin_catalog():
            name = str(item.get("name") or "")
            if not name:
                continue
            source = str(item.get("source") or "")
            inferred_side_effect = source in {"webhook", "mcp"}
            provider = ToolRegistryProvider(
                registry,
                name,
                side_effect=inferred_side_effect or name in (side_effect_names or set()),
            )
            self.register(provider)
            names.append(name)
        return names

    def set_enabled(self, capability_id: str, enabled: bool, *, version: str | None = None) -> bool:
        provider = self._provider_versions.get((capability_id, version)) if version else self._providers.get(capability_id)
        if provider is None:
            return False
        provider.manifest.enabled = bool(enabled)
        return True

    def set_health(self, capability_id: str, health: str, *, version: str | None = None) -> bool:
        provider = self._provider_versions.get((capability_id, version)) if version else self._providers.get(capability_id)
        if provider is None:
            return False
        provider.health = health
        return True

    def snapshot(self) -> list[dict[str, Any]]:
        return [
            {
                **provider.manifest.model_dump(),
                "health": str(getattr(provider, "health", "healthy")),
            }
            for provider in self._provider_versions.values()
        ]

    async def health_check(self, capability_id: str, *, version: str | None = None) -> dict[str, Any]:
        provider = self._provider_versions.get((capability_id, version)) if version else self._providers.get(capability_id)
        if provider is None:
            return {"capability_id": capability_id, "health": "missing"}
        checker = getattr(provider, "health_check", None)
        if checker is None:
            return {
                "capability_id": capability_id,
                "version": provider.manifest.version,
                "health": getattr(provider, "health", "healthy"),
            }
        try:
            result = checker()
            if hasattr(result, "__await__"):
                result = await result
            health = str(result or "healthy")
        except Exception as exc:  # noqa: BLE001 - health failures are isolated
            health = "unhealthy"
            provider.last_error = str(exc)[:500]
        provider.health = health
        return {
            "capability_id": capability_id,
            "version": provider.manifest.version,
            "health": health,
            "error": getattr(provider, "last_error", None),
        }

    async def health_check_all(self) -> list[dict[str, Any]]:
        """Check every registered version independently; one failure is isolated."""
        results: list[dict[str, Any]] = []
        for capability_id, version in sorted(self._provider_versions):
            results.append(await self.health_check(capability_id, version=version))
        return results

    def set_release_allowlist(self, release_id: str, capability_ids: set[str]) -> None:
        self._allowlists[release_id] = set(capability_ids)

    def set_unlocked(self, run_id: str, capability_ids: set[str]) -> None:
        self._unlocked[run_id] = set(capability_ids)

    def discover(
        self, *, release_id: str | None = None, include_disabled: bool = False
    ) -> list[CapabilityManifest]:
        allow = self._allowlists.get(release_id, set()) if release_id else None
        return [
            p.manifest
            for p in self._providers.values()
            if (include_disabled or p.manifest.enabled)
            and (allow is None or p.manifest.id in allow)
        ]

    async def invoke(
        self,
        capability_id: str,
        arguments: dict[str, Any],
        *,
        run_id: str,
        release_id: str,
        policy_input: PolicyInput,
        approved: bool = False,
        idempotency_key: str | None = None,
        capability_version: str | None = None,
    ) -> InvokeResult:
        provider = (
            self._provider_versions.get((capability_id, capability_version))
            if capability_version
            else self._providers.get(capability_id)
        )
        if provider is None:
            return InvokeResult(
                ok=False, error_code=PlatformErrorCode.CAPABILITY_NOT_AUTHORIZED.value
            )
        manifest = provider.manifest
        if str(getattr(provider, "health", "healthy")) not in {"healthy", "ready"}:
            return InvokeResult(ok=False, error_code=PlatformErrorCode.PROVIDER_UNAVAILABLE.value)
        if not manifest.enabled:
            return InvokeResult(ok=False, error_code=PlatformErrorCode.CAPABILITY_DISABLED.value)
        if capability_id not in self._allowlists.get(release_id, set()):
            return InvokeResult(
                ok=False, error_code=PlatformErrorCode.CAPABILITY_NOT_AUTHORIZED.value
            )
        if capability_id not in self._unlocked.get(run_id, set()) and manifest.side_effect:
            return InvokeResult(ok=False, error_code=PlatformErrorCode.CAPABILITY_LOCKED.value)
        if manifest.side_effect or manifest.risk_level.value in {"high", "critical"}:
            policy_input = policy_input.model_copy(
                update={"side_effect": True, "risk_level": manifest.risk_level}
            )
        protected = {
            "url",
            "headers",
            "token",
            "tenant_id",
            "principal_id",
            "connection_id",
            "secret",
            "authorization",
        }
        if any(
            key.lower() in protected
            or any(part in key.lower() for part in ("token", "password", "secret"))
            for key in arguments
        ):
            return InvokeResult(
                ok=False,
                error_code=PlatformErrorCode.RESOURCE_OUT_OF_SCOPE.value,
                hint="identity and transport fields are platform-owned",
            )
        if (
            policy_input.target_tenant_id
            and policy_input.target_tenant_id != policy_input.tenant_id
        ):
            return InvokeResult(ok=False, error_code=PlatformErrorCode.RESOURCE_OUT_OF_SCOPE.value)
        try:
            validate(arguments, manifest.input_schema)
        except ValidationError as exc:
            return InvokeResult(
                ok=False, error_code=PlatformErrorCode.INVALID_INPUT.value, hint=str(exc.message)
            )
        decision = self.policy.evaluate(policy_input)
        if approved and decision.decision != Decision.DENY:
            decision = decision.model_copy(
                update={"decision": Decision.ALLOW, "reason": "persisted approval"}
            )
        if decision.decision == Decision.DENY:
            return InvokeResult(
                ok=False, error_code=PlatformErrorCode.POLICY_DENIED.value, hint=decision.reason
            )
        if decision.decision == Decision.ASK:
            return InvokeResult(
                ok=False, error_code=PlatformErrorCode.APPROVAL_REQUIRED.value, hint=decision.reason
            )
        try:
            result = await provider.invoke(
                arguments,
                context={
                    "run_id": run_id,
                    "release_id": release_id,
                    "idempotency_key": idempotency_key or f"{run_id}:{capability_id}",
                },
            )
        except (KeyError, ValueError) as exc:
            return InvokeResult(
                ok=False, error_code=PlatformErrorCode.INVALID_INPUT.value, hint=str(exc)[:500]
            )
        except TimeoutError:
            return InvokeResult(ok=False, error_code=PlatformErrorCode.TIMEOUT_UNKNOWN.value)
        except Exception as exc:  # noqa: BLE001 - provider failures stay inside the contract
            return InvokeResult(
                ok=False,
                error_code=PlatformErrorCode.PROVIDER_UNAVAILABLE.value,
                hint=str(exc)[:500],
            )
        if result.ok and manifest.output_schema:
            try:
                validate(result.data, manifest.output_schema)
            except ValidationError as exc:
                return InvokeResult(
                    ok=False,
                    error_code=PlatformErrorCode.INVALID_INPUT.value,
                    hint=f"provider response does not match output schema: {exc.message}",
                )
        result.data = redact(result.data)
        result.redacted = True
        return result


class ToolRegistryProvider:
    """Compatibility provider preserving ToolRegistry L0/L1/L2 semantics."""

    def __init__(self, registry: Any, name: str, *, side_effect: bool = False) -> None:
        self.registry = registry
        self.name = name
        item = next((item for item in registry.admin_catalog() if item.get("name") == name), None)
        if item is None:
            raise KeyError(f"tool not found: {name}")
        from shared.platform import RiskLevel, Transport

        self.manifest = CapabilityManifest(
            id=name,
            version="1",
            description=str(item.get("description") or ""),
            input_schema=item.get("parameters") or {"type": "object"},
            output_schema={"type": "object"},
            risk_level=RiskLevel.MEDIUM if side_effect else RiskLevel.LOW,
            permissions=[f"tool:{name}"],
            side_effect=side_effect,
            transport=Transport.INPROCESS,
            provider="tool_registry",
        )

    async def invoke(self, arguments: dict[str, Any], *, context: dict[str, Any]) -> InvokeResult:
        result = await self.registry.call(
            self.name,
            arguments,
            state={"unlocked_tools": [self.name]},
            call_id=str(context.get("idempotency_key") or ""),
        )
        return InvokeResult(
            ok=bool(result.get("ok")),
            data=redact(result),
            error_code=result.get("error_code"),
            redacted=True,
        )


class CallableCapabilityProvider:
    """Adapter for in-process RAG, calculator or Skill handlers."""

    def __init__(self, manifest: CapabilityManifest, handler: Any) -> None:
        self.manifest = manifest
        self.handler = handler

    async def invoke(self, arguments: dict[str, Any], *, context: dict[str, Any]) -> InvokeResult:
        try:
            value = self.handler(arguments, context=context)
            if hasattr(value, "__await__"):
                value = await value
            return value if isinstance(value, InvokeResult) else InvokeResult(ok=True, data=value)
        except Exception as exc:  # noqa: BLE001 - normalize adapter failures
            return InvokeResult(
                ok=False,
                error_code=PlatformErrorCode.PROVIDER_UNAVAILABLE.value,
                hint=str(exc)[:500],
            )
