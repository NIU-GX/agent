"""Signed trigger validation; event payloads remain data, never policy input."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import time
from typing import Any, Protocol

from shared.platform import Budget, PlatformRunCreate
from shared.platform_store import PlatformStore


class TriggerValidationError(ValueError):
    pass


class TriggerDispatcher(Protocol):
    async def enqueue(self, *, trigger: dict[str, Any], event: dict[str, Any]) -> None: ...


class InMemoryTriggerQueue:
    """Deterministic queue used by tests and local Fake Service deployments."""

    def __init__(self) -> None:
        self.items: asyncio.Queue[dict[str, Any]] = asyncio.Queue()

    async def enqueue(self, *, trigger: dict[str, Any], event: dict[str, Any]) -> None:
        await self.items.put({"trigger": trigger, "event": event})

    async def receive(self) -> dict[str, Any]:
        return await self.items.get()

    def task_done(self) -> None:
        self.items.task_done()


class RabbitMQTriggerDispatcher:
    """Durable RabbitMQ transport for already-validated trigger events."""

    exchange_name = "platform.direct"
    queue_name = "platform.triggers"

    def __init__(self, channel: Any) -> None:
        self.channel = channel
        self._exchange: Any | None = None

    async def _ensure_topology(self) -> Any:
        if self._exchange is None:
            from aio_pika import ExchangeType

            self._exchange = await self.channel.declare_exchange(
                self.exchange_name, ExchangeType.DIRECT, durable=True
            )
            queue = await self.channel.declare_queue(self.queue_name, durable=True)
            await queue.bind(self._exchange, routing_key=self.queue_name)
        return self._exchange

    async def enqueue(self, *, trigger: dict[str, Any], event: dict[str, Any]) -> None:
        from aio_pika import DeliveryMode, Message

        exchange = await self._ensure_topology()
        body = json.dumps(
            {"trigger": trigger, "event": event}, ensure_ascii=False, separators=(",", ":")
        ).encode()
        await exchange.publish(
            Message(
                body=body,
                content_type="application/json",
                delivery_mode=DeliveryMode.PERSISTENT,
                message_id=str(event.get("event_id") or ""),
            ),
            routing_key=self.queue_name,
            mandatory=True,
        )


class RabbitMQTriggerConsumer:
    """At-least-once consumer; run creation and Action idempotency handle repeats."""

    queue_name = RabbitMQTriggerDispatcher.queue_name

    async def run(self, connection: Any, handler: Any) -> None:
        channel = await connection.channel()
        queue = await channel.declare_queue(self.queue_name, durable=True)
        async with queue.iterator() as iterator:
            async for message in iterator:
                async with message.process(requeue=True):
                    payload = json.loads(message.body.decode("utf-8"))
                    await handler(payload)


class TriggerRuntime:
    def __init__(
        self,
        store: PlatformStore,
        *,
        secret_resolver=None,
        dispatcher: TriggerDispatcher | None = None,
        clock=None,
    ) -> None:
        self.store = store
        self.secret_resolver = secret_resolver
        self.dispatcher = dispatcher
        self.clock = clock or time.time

    def verify_signature(self, payload: bytes, signature: str, secret: str) -> bool:
        expected = hmac.new(secret.encode(), payload, hashlib.sha256).hexdigest()
        candidate = signature.removeprefix("sha256=")
        return hmac.compare_digest(expected, candidate)

    def validate(
        self,
        trigger: dict[str, Any],
        *,
        tenant_id: str,
        source: str,
        event_id: str,
        payload: bytes,
        signature: str | None = None,
        timestamp: float | None = None,
    ) -> None:
        if not event_id.strip():
            raise TriggerValidationError("event id is required")
        if (
            not trigger.get("enabled", True)
            or trigger.get("tenant_id") != tenant_id
            or trigger.get("source") != source
        ):
            raise TriggerValidationError("trigger is not registered for this tenant/source")
        window = float(trigger.get("config", {}).get("timestamp_window_seconds", 300))
        if timestamp is not None and abs(self.clock() - float(timestamp)) > window:
            raise TriggerValidationError("event timestamp outside accepted window")
        reference = trigger.get("config", {}).get("secret_reference")
        if reference:
            if self.secret_resolver is None:
                raise TriggerValidationError("trigger secret resolver unavailable")
            try:
                secret = self.secret_resolver(reference)
            except Exception as exc:
                raise TriggerValidationError("trigger secret unavailable") from exc
            if not signature or not self.verify_signature(payload, signature, secret):
                raise TriggerValidationError("invalid event signature")
        elif trigger.get("config", {}).get("require_signature", False):
            raise TriggerValidationError("event signature is required")

    async def accept(
        self,
        trigger: dict[str, Any],
        *,
        tenant_id: str,
        source: str,
        event_id: str,
        payload: dict[str, Any],
        signature: str | None = None,
        timestamp: float | None = None,
    ) -> dict[str, Any]:
        import json

        raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
        self.validate(
            trigger,
            tenant_id=tenant_id,
            source=source,
            event_id=event_id,
            payload=raw,
            signature=signature,
            timestamp=timestamp,
        )
        event = await self.store.accept_trigger_event(
            tenant_id=tenant_id,
            source=source,
            event_id=event_id,
            trigger_id=str(trigger["id"]),
            payload=payload,
        )
        if event["duplicate"]:
            return event
        budget = Budget.model_validate(trigger.get("budget") or {})
        run = await self.store.create_run(
            PlatformRunCreate(
                tenant_id=tenant_id,
                principal_id=str(trigger.get("principal_id") or "trigger"),
                agent_release_id=str(trigger["agent_release_id"]),
                trigger_source=source,
                budget=budget,
                release_snapshot={
                    "capability_allowlist": list(trigger.get("capability_allowlist") or []),
                    "resource_scope": trigger.get("resource_scope") or {},
                },
            )
        )
        event = await self.store.accept_trigger_event(
            tenant_id=tenant_id,
            source=source,
            event_id=event_id,
            trigger_id=str(trigger["id"]),
            payload=payload,
            run_id=run["id"],
        )
        event["duplicate"] = False
        event["run_id"] = run["id"]
        if self.dispatcher is not None:
            await self.dispatcher.enqueue(
                trigger={
                    "id": trigger["id"],
                    "agent_release_id": trigger["agent_release_id"],
                    "capability_allowlist": list(trigger.get("capability_allowlist") or []),
                    "resource_scope": trigger.get("resource_scope") or {},
                    "budget": budget.model_dump(),
                },
                event={
                    "event_id": event_id,
                    "tenant_id": tenant_id,
                    "source": source,
                    "run_id": run["id"],
                    "payload": payload,
                },
            )
        return event
