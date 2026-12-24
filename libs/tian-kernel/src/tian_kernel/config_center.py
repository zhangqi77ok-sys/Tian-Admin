"""Distributed hot-reload config center (Global -> Service -> Tenant) with validation & rollback."""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any, TypeVar

from pydantic import BaseModel, ValidationError
from tian_contracts.config import ConfigChangeEvent, ConfigEntry, ConfigScope
from tian_contracts.events import DomainEventEnvelope, EventSubjects

from tian_kernel.messaging import EventBroker

TModel = TypeVar("TModel", bound=BaseModel)
ConfigChangeCallback = Callable[[ConfigEntry], Awaitable[None] | None]


class ConfigValidationError(ValueError):
    """Raised when a dynamic configuration payload fails Pydantic schema validation."""


class DistributedConfigCenter:
    """Versioned 3-tier dynamic configuration store with rollback and real-time EventBroker broadcast."""

    def __init__(self, broker: EventBroker | None = None) -> None:
        self._broker = broker
        # (namespace, key, scope, scope_id) -> list[ConfigEntry] (ordered by version asc)
        self._history: dict[tuple[str, str, ConfigScope, str], list[ConfigEntry]] = {}
        self._schemas: dict[tuple[str, str], type[BaseModel]] = {}

    def register_schema(self, namespace: str, key: str, schema: type[BaseModel]) -> None:
        """Bind a Pydantic v2 schema to validate all future writes for (namespace, key)."""
        self._schemas[(namespace, key)] = schema

    def _validate(self, namespace: str, key: str, value: Any) -> Any:
        schema = self._schemas.get((namespace, key))
        if schema is None:
            return value
        try:
            validated = schema.model_validate(value)
        except ValidationError as exc:
            raise ConfigValidationError(f"Invalid config for {namespace}.{key}: {exc}") from exc
        return validated.model_dump(mode="json")

    async def put(
        self,
        namespace: str,
        key: str,
        value: Any,
        *,
        scope: ConfigScope = ConfigScope.GLOBAL,
        scope_id: str = "global",
        updated_by: str = "system",
        reason: str = "",
    ) -> ConfigEntry:
        """Validate, version, store, and broadcast a dynamic config change."""
        normalized_value = self._validate(namespace, key, value)
        bucket_key = (namespace, key, scope, scope_id)
        versions = self._history.setdefault(bucket_key, [])
        next_version = (versions[-1].version + 1) if versions else 1
        entry = ConfigEntry(
            namespace=namespace,
            key=key,
            scope=scope,
            scope_id=scope_id,
            value=normalized_value,
            version=next_version,
            updated_by=updated_by,
            reason=reason,
            updated_at=datetime.now(UTC),
        )
        versions.append(entry)
        await self._broadcast(entry)
        return entry

    async def rollback(
        self,
        namespace: str,
        key: str,
        target_version: int,
        *,
        scope: ConfigScope = ConfigScope.GLOBAL,
        scope_id: str = "global",
        updated_by: str = "system",
    ) -> ConfigEntry:
        """Roll back a configuration key to a previous historical version as a new monotonic version."""
        bucket_key = (namespace, key, scope, scope_id)
        versions = self._history.get(bucket_key, [])
        match = next((v for v in versions if v.version == target_version), None)
        if match is None:
            raise KeyError(f"Version {target_version} not found for {namespace}.{key} ({scope}:{scope_id})")
        return await self.put(
            namespace,
            key,
            match.value,
            scope=scope,
            scope_id=scope_id,
            updated_by=updated_by,
            reason=f"rollback to v{target_version}",
        )

    def get_history(
        self,
        namespace: str,
        key: str,
        *,
        scope: ConfigScope = ConfigScope.GLOBAL,
        scope_id: str = "global",
    ) -> list[ConfigEntry]:
        return list(self._history.get((namespace, key, scope, scope_id), []))

    def get_effective(
        self,
        namespace: str,
        key: str,
        *,
        service_name: str | None = None,
        tenant_id: str | None = None,
        default: Any = None,
    ) -> Any:
        """Resolve effective config with 3-tier precedence: TENANT > SERVICE > GLOBAL."""
        candidates: list[tuple[ConfigScope, str]] = []
        if tenant_id:
            candidates.append((ConfigScope.TENANT, tenant_id))
        if service_name:
            candidates.append((ConfigScope.SERVICE, service_name))
        candidates.append((ConfigScope.GLOBAL, "global"))

        for scope, sid in candidates:
            versions = self._history.get((namespace, key, scope, sid))
            if versions:
                return versions[-1].value
        return default

    def get_effective_entry(
        self,
        namespace: str,
        key: str,
        *,
        service_name: str | None = None,
        tenant_id: str | None = None,
    ) -> ConfigEntry | None:
        candidates: list[tuple[ConfigScope, str]] = []
        if tenant_id:
            candidates.append((ConfigScope.TENANT, tenant_id))
        if service_name:
            candidates.append((ConfigScope.SERVICE, service_name))
        candidates.append((ConfigScope.GLOBAL, "global"))
        for scope, sid in candidates:
            versions = self._history.get((namespace, key, scope, sid))
            if versions:
                return versions[-1]
        return None

    def list_latest(self, namespace: str | None = None) -> list[ConfigEntry]:
        items: list[ConfigEntry] = []
        for (ns, _key, _scope, _sid), versions in self._history.items():
            if namespace is not None and ns != namespace:
                continue
            if versions:
                items.append(versions[-1])
        return items

    async def _broadcast(self, entry: ConfigEntry) -> None:
        if self._broker is None:
            return
        change = ConfigChangeEvent(
            namespace=entry.namespace,
            key=entry.key,
            scope=entry.scope,
            scope_id=entry.scope_id,
            version=entry.version,
        )
        envelope = DomainEventEnvelope(
            subject=EventSubjects.CONFIG_CHANGED,
            root_tenant_id=entry.scope_id if entry.scope == ConfigScope.TENANT else "global",
            tenant_id=entry.scope_id if entry.scope == ConfigScope.TENANT else "global",
            actor_id=entry.updated_by,
            source_service="config-center",
            payload=change.model_dump(mode="json"),
        )
        await self._broker.publish(envelope)


class ConfigWatcher:
    """In-process hot-reload configuration watcher with fail-safe Pydantic validation and callbacks."""

    def __init__(
        self,
        center: DistributedConfigCenter,
        *,
        service_name: str,
        broker: EventBroker | None = None,
        reconcile_interval_seconds: float = 30.0,
    ) -> None:
        self._center = center
        self._service_name = service_name
        self._broker = broker
        self._reconcile_interval = reconcile_interval_seconds
        self._snapshot: dict[tuple[str, str, str | None], ConfigEntry] = {}
        self._callbacks: dict[tuple[str, str], list[ConfigChangeCallback]] = {}
        self._typed_schemas: dict[tuple[str, str], type[BaseModel]] = {}
        self._reconcile_task: asyncio.Task[None] | None = None
        if broker is not None:
            broker.subscribe(
                EventSubjects.CONFIG_CHANGED,
                self._on_broker_event,
                consumer_group=f"config-watcher-{service_name}",
            )

    def watch(
        self,
        namespace: str,
        key: str,
        callback: ConfigChangeCallback,
        *,
        schema: type[BaseModel] | None = None,
    ) -> None:
        """Register an on_change callback and optional Pydantic schema for fail-safe hot reload."""
        if schema is not None:
            self._typed_schemas[(namespace, key)] = schema
        self._callbacks.setdefault((namespace, key), []).append(callback)
        # Hydrate initial snapshot if already present
        entry = self._center.get_effective_entry(namespace, key, service_name=self._service_name)
        if entry is not None:
            self._snapshot[(namespace, key, None)] = entry

    def get(self, namespace: str, key: str, *, tenant_id: str | None = None, default: Any = None) -> Any:
        cached = self._snapshot.get((namespace, key, tenant_id))
        if cached is not None:
            return cached.value
        val = self._center.get_effective(
            namespace,
            key,
            service_name=self._service_name,
            tenant_id=tenant_id,
            default=default,
        )
        return val

    def get_model(
        self,
        namespace: str,
        key: str,
        model_cls: type[TModel],
        *,
        tenant_id: str | None = None,
    ) -> TModel | None:
        raw = self.get(namespace, key, tenant_id=tenant_id)
        if raw is None:
            return None
        return model_cls.model_validate(raw)

    async def _on_broker_event(self, envelope: DomainEventEnvelope) -> None:
        change = ConfigChangeEvent.model_validate(envelope.payload)
        tenant_id = change.scope_id if change.scope == ConfigScope.TENANT else None
        if change.scope == ConfigScope.SERVICE and change.scope_id != self._service_name:
            return
        entry = self._center.get_effective_entry(
            change.namespace,
            change.key,
            service_name=self._service_name,
            tenant_id=tenant_id,
        )
        if entry is None:
            return
        await self._apply_entry(entry, tenant_id=tenant_id)

    async def _apply_entry(self, entry: ConfigEntry, *, tenant_id: str | None = None) -> bool:
        schema = self._typed_schemas.get((entry.namespace, entry.key))
        if schema is not None:
            try:
                schema.model_validate(entry.value)
            except ValidationError:
                # Fail-safe: keep previous valid snapshot intact
                return False

        self._snapshot[(entry.namespace, entry.key, tenant_id)] = entry
        for cb in self._callbacks.get((entry.namespace, entry.key), []):
            res = cb(entry)
            if inspect.isawaitable(res):
                await res
        return True

    async def reconcile_once(self) -> int:
        """Periodic version check to recover from any missed broadcast."""
        updated = 0
        for ns, key in list(self._callbacks.keys()):
            entry = self._center.get_effective_entry(ns, key, service_name=self._service_name)
            if entry is None:
                continue
            prev = self._snapshot.get((ns, key, None))
            if prev is None or prev.version < entry.version:
                if await self._apply_entry(entry, tenant_id=None):
                    updated += 1
        return updated

    def start_background_reconcile(self) -> None:
        if self._reconcile_task is None:
            self._reconcile_task = asyncio.create_task(
                self._reconcile_loop(), name=f"cfg-reconcile-{self._service_name}"
            )

    async def stop_background_reconcile(self) -> None:
        if self._reconcile_task is not None:
            self._reconcile_task.cancel()
            try:
                await self._reconcile_task
            except asyncio.CancelledError:
                pass
            self._reconcile_task = None

    async def _reconcile_loop(self) -> None:
        while True:
            await asyncio.sleep(self._reconcile_interval)
            await self.reconcile_once()
