"""Unified async EventBroker with idempotent consumer deduplication (In-Memory & NATS/FastStream ready)."""

from __future__ import annotations

import inspect
import os
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from typing import Any, Protocol, runtime_checkable

from tian_contracts.events import DomainEventEnvelope

EnvelopeHandler = Callable[[DomainEventEnvelope], Awaitable[None] | None]


@runtime_checkable
class EventBroker(Protocol):
    """Protocol for publishing and subscribing to DomainEventEnvelope across services."""

    async def publish(self, event: DomainEventEnvelope) -> None: ...

    def subscribe(
        self, subject: str, handler: EnvelopeHandler, *, consumer_group: str = "default"
    ) -> None: ...


class IdempotencyGuard:
    """Bounded LRU event_id deduplication guard preventing duplicate event processing."""

    def __init__(self, max_entries: int = 50_000) -> None:
        self._max_entries = max_entries
        self._seen: OrderedDict[str, None] = OrderedDict()

    def mark_if_new(self, key: str) -> bool:
        if key in self._seen:
            self._seen.move_to_end(key)
            return False
        self._seen[key] = None
        if len(self._seen) > self._max_entries:
            self._seen.popitem(last=False)
        return True


class InMemoryEventBroker:
    """Zero-Docker in-process EventBroker with consumer-group idempotency & wildcard support."""

    def __init__(self) -> None:
        self.published: list[DomainEventEnvelope] = []
        self._subscribers: dict[str, list[tuple[str, EnvelopeHandler]]] = {}
        self._idempotency = IdempotencyGuard()

    def subscribe(self, subject: str, handler: EnvelopeHandler, *, consumer_group: str = "default") -> None:
        self._subscribers.setdefault(subject, []).append((consumer_group, handler))

    async def publish(self, event: DomainEventEnvelope) -> None:
        self.published.append(event)
        targets = list(self._subscribers.get(event.subject, []))
        if event.subject != "*":
            targets.extend(self._subscribers.get("*", []))

        for group, handler in targets:
            dedup_key = f"{group}:{event.event_id}"
            if not self._idempotency.mark_if_new(dedup_key):
                continue
            res = handler(event)
            if inspect.isawaitable(res):
                await res

    def clear(self) -> None:
        self.published.clear()


class NatsJetStreamBroker:
    """Production NATS JetStream broker adapter (uses optional `nats-py`)."""

    def __init__(self, servers: str | list[str] = "nats://nats:4222") -> None:
        self._servers = servers
        self._nc: Any = None
        self._js: Any = None
        self._pending: list[tuple[str, str, EnvelopeHandler]] = []
        self._idempotency = IdempotencyGuard()

    async def connect(self) -> None:
        import nats  # type: ignore[import-not-found]

        self._nc = await nats.connect(servers=self._servers)
        self._js = self._nc.jetstream()
        await self._ensure_stream()
        for subject, group, handler in self._pending:
            await self._bind(subject, group, handler)
        self._pending.clear()

    async def _ensure_stream(self) -> None:
        try:
            await self._js.add_stream(name="TIAN", subjects=["tian.>"])
        except Exception:
            await self._js.stream_info("TIAN")

    async def _bind(self, subject: str, group: str, handler: EnvelopeHandler) -> None:
        async def _cb(msg: Any) -> None:
            envelope = DomainEventEnvelope.model_validate_json(msg.data.decode("utf-8"))
            if not self._idempotency.mark_if_new(f"{group}:{envelope.event_id}"):
                ack = getattr(msg, "ack", None)
                if ack is not None:
                    await ack()
                return
            res = handler(envelope)
            if inspect.isawaitable(res):
                await res
            ack = getattr(msg, "ack", None)
            if ack is not None:
                await ack()

        nats_subject = ">" if subject == "*" else subject
        durable = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in group)[:64] or "default"
        await self._js.subscribe(nats_subject, cb=_cb, durable=durable, queue=group, manual_ack=True)

    def subscribe(self, subject: str, handler: EnvelopeHandler, *, consumer_group: str = "default") -> None:
        self._pending.append((subject, consumer_group, handler))

    async def publish(self, event: DomainEventEnvelope) -> None:
        if self._js is None:
            raise RuntimeError("NatsJetStreamBroker is not connected. Call await connect() first.")
        await self._js.publish(event.subject, event.model_dump_json().encode("utf-8"))

    async def close(self) -> None:
        if self._nc is not None:
            await self._nc.drain()
            self._nc = None
            self._js = None


def build_event_broker(nats_url: str | None = None) -> EventBroker:
    """Use NATS JetStream when NATS_URL is configured; otherwise stay in-process."""
    url = (nats_url if nats_url is not None else os.getenv("NATS_URL", "")).strip()
    if url:
        return NatsJetStreamBroker(url)
    return InMemoryEventBroker()
