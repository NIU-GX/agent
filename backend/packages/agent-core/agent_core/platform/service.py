"""HTTP service boundary: credentials and endpoint selection stay outside model arguments."""

from __future__ import annotations

from typing import Any

import httpx
from shared.platform import CapabilityManifest, InvokeResult, PlatformErrorCode

from agent_core.platform.governance import SecretProvider, redact


class ServiceClient:
    def __init__(
        self,
        *,
        base_url: str,
        secret_reference: str | None = None,
        secret_provider: SecretProvider | None = None,
        timeout: float = 30,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.secret_reference = secret_reference
        self.secret_provider = secret_provider
        self.timeout = timeout

    async def request(
        self, method: str, path: str, payload: dict[str, Any] | None = None
    ) -> InvokeResult:
        headers: dict[str, str] = {}
        try:
            if self.secret_reference:
                if self.secret_provider is None:
                    return InvokeResult(ok=False, error_code=PlatformErrorCode.SECRET_UNAVAILABLE.value)
                headers["Authorization"] = (
                    f"Bearer {self.secret_provider.resolve(self.secret_reference)}"
                )
            async with httpx.AsyncClient(base_url=self.base_url, timeout=self.timeout) as client:
                response = await client.request(method, path, json=payload, headers=headers)
            try:
                body = response.json()
            except ValueError:
                body = {"text": response.text[:4000]}
            if response.is_success:
                return InvokeResult(
                    ok=True,
                    data=redact(body),
                    request_id=response.headers.get("x-request-id"),
                    redacted=True,
                )
            return InvokeResult(
                ok=False,
                data=redact(body),
                error_code="service_4xx" if response.status_code < 500 else "service_5xx",
                request_id=response.headers.get("x-request-id"),
                redacted=True,
            )
        except httpx.TimeoutException:
            return InvokeResult(ok=False, error_code=PlatformErrorCode.TIMEOUT_UNKNOWN.value)
        except (KeyError, LookupError):
            return InvokeResult(ok=False, error_code=PlatformErrorCode.SECRET_UNAVAILABLE.value)
        except httpx.HTTPError as exc:
            return InvokeResult(
                ok=False,
                error_code=PlatformErrorCode.PROVIDER_UNAVAILABLE.value,
                hint=str(exc)[:500],
            )


class ServiceAdapterProvider:
    def __init__(
        self,
        manifest: CapabilityManifest,
        client: ServiceClient,
        *,
        path: str,
        method: str = "POST",
    ) -> None:
        self.manifest, self.client, self.path, self.method = manifest, client, path, method

    async def invoke(self, arguments: dict[str, Any], *, context: dict[str, Any]) -> InvokeResult:
        forbidden = {
            "url",
            "headers",
            "token",
            "tenant_id",
            "principal_id",
            "connection_id",
            "authorization",
            "cookie",
            "api_key",
        }

        def contains_forbidden(value: Any) -> bool:
            if isinstance(value, dict):
                return any(
                    str(key).lower() in forbidden
                    or any(part in str(key).lower() for part in ("token", "password", "secret"))
                    or contains_forbidden(item)
                    for key, item in value.items()
                )
            if isinstance(value, list):
                return any(contains_forbidden(item) for item in value)
            return False

        if contains_forbidden(arguments):
            return InvokeResult(
                ok=False,
                error_code=PlatformErrorCode.INVALID_INPUT.value,
                hint="transport fields are platform-owned",
            )
        return await self.client.request(self.method, self.path, arguments)
