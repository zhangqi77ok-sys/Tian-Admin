"""Domain event contract and EventBus implementations (in-memory & optional NATS JetStream)."""

from __future__ import annotations

import inspect
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any, Protocol, runtime_checkable

from pydantic import BaseModel, Field

from tian_auth_sdk.sharding import generate_uuid7
from tian_auth_sdk.telemetry import (
    SpanKind,
    get_current_span_id,
    get_current_trace_id,
    get_global_trace_exporter,
    start_span,
)


class DomainEvent(BaseModel):
    """Immutable cross-service domain event envelope."""

    event_id: str = Field(default_factory=generate_uuid7)
    event_type: str
    root_tenant_id: str
    tenant_id: str
    actor_id: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)
    occurred_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    trace_id: str | None = Field(default_factory=get_current_trace_id)
    span_id: str | None = Field(default_factory=get_current_span_id)


EventHandler = Callable[[DomainEvent], Awaitable[None] | None]


@runtime_checkable
class EventBus(Protocol):
    """Abstract async event bus protocol for publishing and subscribing to DomainEvents."""

    async def publish(self, event: DomainEvent) -> None: ...

    def subscribe(self, event_type: str, handler: EventHandler) -> None: ...


class InMemoryEventBus:
    """In-process EventBus implementation for local development, unit tests, and E2E wiring."""

    def __init__(self) -> None:
        self.published_events: list[DomainEvent] = []
        self._subscribers: dict[str, list[EventHandler]] = {}

    def subscribe(self, event_type: str, handler: EventHandler) -> None:
        """Register a handler for a specific event_type or '*' to receive all events."""
        self._subscribers.setdefault(event_type, []).append(handler)

    async def publish(self, event: DomainEvent) -> None:
        """Record the event, auto-fill trace metadata, and invoke matching subscribers."""
        updates: dict[str, Any] = {}
        if not event.trace_id:
            active_trace = get_current_trace_id()
            if active_trace:
                updates["trace_id"] = active_trace
        if not event.span_id:
            active_span = get_current_span_id()
            if active_span:
                updates["span_id"] = active_span
        if updates:
            event = event.model_copy(update=updates)

        self.published_events.append(event)
        handlers = list(self._subscribers.get(event.event_type, []))
        if event.event_type != "*":
            handlers.extend(self._subscribers.get("*", []))

        async def _dispatch() -> None:
            for handler in handlers:
                result = handler(event)
                if inspect.isawaitable(result):
                    await result

        if event.trace_id and get_global_trace_exporter() is not None:
            async with start_span(
                f"event.publish:{event.event_type}",
                service_name="event-bus",
                kind=SpanKind.EVENT,
                trace_id=event.trace_id,
                parent_span_id=event.span_id,
                attributes={
                    "event.id": event.event_id,
                    "event.type": event.event_type,
                    "event.tenant_id": event.tenant_id,
                },
            ):
                await _dispatch()
        else:
            await _dispatch()

    def clear(self) -> None:
        """Clear recorded published events."""
        self.published_events.clear()


class NatsEventBus:
    """Optional NATS JetStream EventBus adapter (requires optional dependency `nats-py`)."""

    def __init__(
        self,
        servers: str | list[str] = "nats://127.0.0.1:4222",
        *,
        subject_prefix: str = "ehs.events",
    ) -> None:
        self._servers = servers
        self._subject_prefix = subject_prefix.rstrip(".")
        self._nc: Any = None
        self._js: Any = None
        self._pending_subscriptions: list[tuple[str, EventHandler]] = []

    async def connect(self) -> None:
        """Connect to NATS and initialize JetStream context."""
        try:
            import nats  # type: ignore[import-not-found]
        except ImportError as exc:
            raise RuntimeError(
                "NatsEventBus requires optional dependency 'nats-py'. "
                "Install with: pip install 'tian-auth-sdk[nats]'"
            ) from exc

        self._nc = await nats.connect(servers=self._servers)
        self._js = self._nc.jetstream()

        for event_type, handler in self._pending_subscriptions:
            await self._bind_subscription(event_type, handler)
        self._pending_subscriptions.clear()

    def _subject_for(self, event_type: str) -> str:
        suffix = ">" if event_type == "*" else event_type
        return f"{self._subject_prefix}.{suffix}"

    async def _bind_subscription(self, event_type: str, handler: EventHandler) -> None:
        async def _cb(msg: Any) -> None:
            event = DomainEvent.model_validate_json(msg.data.decode("utf-8"))
            res = handler(event)
            if inspect.isawaitable(res):
                await res

        await self._nc.subscribe(self._subject_for(event_type), cb=_cb)

    def subscribe(self, event_type: str, handler: EventHandler) -> None:
        """Register a handler; bound automatically on connect()."""
        self._pending_subscriptions.append((event_type, handler))

    async def publish(self, event: DomainEvent) -> None:
        """Publish a JSON-encoded DomainEvent to NATS JetStream."""
        if self._js is None:
            raise RuntimeError("NatsEventBus is not connected. Call await connect() first.")
        data = event.model_dump_json().encode("utf-8")
        await self._js.publish(self._subject_for(event.event_type), data)

    async def close(self) -> None:
        """Drain and close the NATS connection."""
        if self._nc is not None:
            await self._nc.drain()
            self._nc = None
            self._js = None
