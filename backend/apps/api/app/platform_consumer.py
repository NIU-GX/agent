"""RabbitMQ consumer for validated platform trigger events."""

from __future__ import annotations

import asyncio
from typing import Any

import aio_pika
from agent_core.platform import RabbitMQTriggerConsumer
from shared.config import settings
from shared.logging import get_logger

from app.core.deps import get_app_state
from app.core.run_tracking import track_run

logger = get_logger(__name__)


async def handle_trigger(message: dict[str, Any]) -> None:
    state = await get_app_state()
    event = message.get("event") or {}
    trigger = message.get("trigger") or {}
    run_id = str(event.get("run_id") or "")
    if not run_id:
        raise ValueError("platform trigger message has no run_id")
    run = await state.platform_store.get_run(run_id, tenant_id=str(event.get("tenant_id") or ""))
    if run is None:
        raise ValueError("platform trigger run not found")
    payload = event.get("payload")
    prompt = payload if isinstance(payload, str) else (payload or {}).get("message", payload)
    prompt = str(prompt or "trigger event")

    async def events():
        async for item in state.agent.run_stream(
            message=prompt,
            session_id=run_id,
            run_id=run_id,
            fixed_policy="react",
            forced_unlocked=list(trigger.get("capability_allowlist") or []),
        ):
            yield item

    async for _event in track_run(
        state.run_store,
        events(),
        run_id=run_id,
        session_id=run_id,
        tenant_id=run["tenant_id"],
        principal_id=run["principal_id"],
        platform_store=state.platform_store,
        platform_metrics=state.platform_metrics,
        release_id=run["agent_release_id"],
    ):
        pass


async def main() -> None:
    connection = await aio_pika.connect_robust(settings.rabbitmq_url)
    try:
        await RabbitMQTriggerConsumer().run(connection, handle_trigger)
    finally:
        await connection.close()


if __name__ == "__main__":
    asyncio.run(main())
