"""Deterministic reference provider used by contract and recovery tests."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any

from shared.platform import (
    CapabilityManifest,
    InvokeResult,
    PlatformErrorCode,
    RiskLevel,
    Transport,
)

from agent_core.platform.governance import redact


@dataclass
class FakeServiceProvider:
    name: str = "fake.service"
    records: dict[str, dict[str, Any]] = field(default_factory=dict)
    calls: list[dict[str, Any]] = field(default_factory=list)
    timeout: bool = False
    manifest: CapabilityManifest = field(init=False)
    _versions: dict[str, int] = field(default_factory=dict, init=False, repr=False)
    _results: dict[str, InvokeResult] = field(default_factory=dict, init=False, repr=False)

    def __post_init__(self) -> None:
        self.manifest = CapabilityManifest(
            id=self.name,
            version="1",
            description="Deterministic reference service",
            input_schema={
                "type": "object",
                "properties": {
                    "record_id": {"type": "string"},
                    "value": {},
                    "expected_version": {"type": "integer", "minimum": 0},
                },
                "required": ["record_id"],
                "additionalProperties": False,
            },
            output_schema={"type": "object"},
            risk_level=RiskLevel.MEDIUM,
            permissions=["fake.read", "fake.write"],
            side_effect=True,
            transport=Transport.INPROCESS,
            provider="fake",
        )

    async def invoke(self, arguments: dict[str, Any], *, context: dict[str, Any]) -> InvokeResult:
        idempotency_key = str(context.get("idempotency_key") or "")
        if idempotency_key and idempotency_key in self._results:
            cached = self._results[idempotency_key]
            return cached.model_copy(deep=True)
        if self.timeout:
            await asyncio.sleep(0)
            return InvokeResult(ok=False, error_code=PlatformErrorCode.TIMEOUT_UNKNOWN.value)
        record_id = str(arguments["record_id"])
        expected = arguments.get("expected_version")
        actual = self._versions.get(record_id, 0)
        if expected is not None and int(expected) != actual:
            return InvokeResult(
                ok=False,
                error_code=PlatformErrorCode.VERSION_CONFLICT.value,
                data={"record_id": record_id, "version": actual},
            )
        self.calls.append(
            {"arguments": redact(arguments), "context": {"run_id": context.get("run_id")}}
        )
        if "value" in arguments:
            self.records[record_id] = dict(arguments["value"] or {})
            actual += 1
            self._versions[record_id] = actual
        result = InvokeResult(
            ok=True,
            data={
                "record_id": record_id,
                "value": redact(self.records.get(record_id, {})),
                "version": actual,
            },
        )
        if idempotency_key:
            self._results[idempotency_key] = result.model_copy(deep=True)
        return result

    async def verify(self, record_id: str, *, expected_version: int | None = None) -> InvokeResult:
        if str(record_id) not in self.records:
            return InvokeResult(
                ok=False,
                error_code=PlatformErrorCode.PROVIDER_UNAVAILABLE.value,
                data={"record_id": str(record_id), "present": False},
            )
        actual = self._versions.get(record_id, 0)
        if expected_version is not None and actual < expected_version:
            return InvokeResult(ok=False, error_code=PlatformErrorCode.VERSION_CONFLICT.value)
        return InvokeResult(
            ok=True,
            data={
                "record_id": record_id,
                "value": redact(self.records.get(record_id, {})),
                "version": actual,
            },
        )
