"""Three-tier hot-pluggable plugin kernel: L1 SPI, L2 Business Modules, L3 Sandbox."""

from __future__ import annotations

import asyncio
import json
import sys
from dataclasses import dataclass
from typing import Any

from tian_contracts.events import DomainEventEnvelope, EventSubjects
from tian_contracts.plugins import PluginManifest, PluginMenuSpec, PluginRouteSpec, PluginStatus

from tian_kernel.messaging import EventBroker


class PluginError(RuntimeError):
    """Base error for plugin lifecycle or sandbox failures."""


class PluginSandboxTimeoutError(PluginError):
    """Raised when an L3 out-of-process sandbox plugin exceeds its execution timeout."""


@dataclass
class _SpiRegistration[TSpi]:
    name: str
    impl: TSpi
    enabled: bool = True
    priority: int = 100


class SpiRegistry[TSpi]:
    """L1 In-Process hot-pluggable SPI registry for typed Protocol extensions."""

    def __init__(self, category: str) -> None:
        self.category = category
        self._items: dict[str, _SpiRegistration[TSpi]] = {}

    def register(self, name: str, impl: TSpi, *, enabled: bool = True, priority: int = 100) -> None:
        self._items[name] = _SpiRegistration(name=name, impl=impl, enabled=enabled, priority=priority)

    def unregister(self, name: str) -> bool:
        return self._items.pop(name, None) is not None

    def set_enabled(self, name: str, enabled: bool) -> None:
        if name not in self._items:
            raise KeyError(f"SPI plugin {name!r} not found in category {self.category!r}")
        self._items[name].enabled = enabled

    def get(self, name: str) -> TSpi:
        item = self._items.get(name)
        if item is None or not item.enabled:
            raise KeyError(f"Enabled SPI plugin {name!r} not found in category {self.category!r}")
        return item.impl

    def list_enabled(self) -> list[tuple[str, TSpi]]:
        active = [it for it in self._items.values() if it.enabled]
        active.sort(key=lambda it: it.priority)
        return [(it.name, it.impl) for it in active]

    def list_all(self) -> list[dict[str, Any]]:
        return [
            {"name": it.name, "category": self.category, "enabled": it.enabled, "priority": it.priority}
            for it in sorted(self._items.values(), key=lambda x: x.priority)
        ]


class ModulePluginRegistry:
    """L2 Business Module hot-registration hub (vertical microservices: IoT, AI, EHS, CRM)."""

    def __init__(self, broker: EventBroker | None = None) -> None:
        self._broker = broker
        self._manifests: dict[str, PluginManifest] = {}

    async def register_module(self, manifest: PluginManifest) -> PluginManifest:
        self._manifests[manifest.plugin_id] = manifest
        await self._emit_state(manifest, "REGISTERED")
        return manifest

    async def set_status(self, plugin_id: str, status: PluginStatus) -> PluginManifest:
        current = self._manifests.get(plugin_id)
        if current is None:
            raise KeyError(f"Module plugin {plugin_id!r} not registered.")
        updated = current.model_copy(update={"status": status})
        self._manifests[plugin_id] = updated
        await self._emit_state(updated, f"STATUS_{status}")
        return updated

    async def uninstall(self, plugin_id: str) -> bool:
        removed = self._manifests.pop(plugin_id, None)
        if removed is None:
            return False
        await self._emit_state(removed, "UNINSTALLED")
        return True

    def get(self, plugin_id: str) -> PluginManifest | None:
        return self._manifests.get(plugin_id)

    def list_modules(self, *, enabled_only: bool = False) -> list[PluginManifest]:
        items = list(self._manifests.values())
        if enabled_only:
            items = [m for m in items if m.status == PluginStatus.ENABLED]
        return sorted(items, key=lambda m: m.plugin_id)

    def active_routes(self) -> list[PluginRouteSpec]:
        routes: list[PluginRouteSpec] = []
        for mod in self.list_modules(enabled_only=True):
            routes.extend(mod.routes)
        return routes

    def active_menus(self) -> list[PluginMenuSpec]:
        menus: list[PluginMenuSpec] = []
        for mod in self.list_modules(enabled_only=True):
            menus.extend(mod.menus)
        return sorted(menus, key=lambda m: (m.sort_order, m.code))

    def active_permissions(self) -> list[str]:
        perms: set[str] = set()
        for mod in self.list_modules(enabled_only=True):
            perms.update(mod.permissions)
        return sorted(perms)

    async def _emit_state(self, manifest: PluginManifest, action: str) -> None:
        if self._broker is None:
            return
        await self._broker.publish(
            DomainEventEnvelope(
                subject=EventSubjects.PLUGIN_STATE_CHANGED,
                root_tenant_id="global",
                tenant_id="global",
                source_service="plugin-registry",
                payload={
                    "plugin_id": manifest.plugin_id,
                    "version": manifest.version,
                    "status": str(manifest.status),
                    "action": action,
                },
            )
        )


_SANDBOX_RUNNER_CODE = """
import json, sys, types

req = json.loads(sys.stdin.read())
source = req["source"]
fn_name = req["function"]
payload = req["payload"]

ns = {"__builtins__": {
    "abs": abs, "all": all, "any": any, "bool": bool, "dict": dict,
    "enumerate": enumerate, "float": float, "int": int, "len": len,
    "list": list, "max": max, "min": min, "round": round, "set": set,
    "sorted": sorted, "str": str, "sum": sum, "tuple": tuple, "zip": zip,
    "ValueError": ValueError, "TypeError": TypeError, "KeyError": KeyError,
}}
exec(compile(source, "<sandbox-plugin>", "exec"), ns, ns)
fn = ns.get(fn_name)
if not callable(fn):
    raise RuntimeError(f"Sandbox plugin missing callable {fn_name!r}")
result = fn(payload)
sys.stdout.write(json.dumps({"ok": True, "result": result}, ensure_ascii=False))
"""


class SubprocessPluginSandbox:
    """L3 Out-of-Process crash-isolated sandbox for untrusted vendor/tenant plugins."""

    MAX_SOURCE_BYTES = 32_768

    def __init__(self, *, timeout_seconds: float = 3.0) -> None:
        self.timeout_seconds = timeout_seconds

    async def execute(self, plugin_source: str, function_name: str, payload: dict[str, Any]) -> Any:
        if len(plugin_source.encode("utf-8")) > self.MAX_SOURCE_BYTES:
            raise PluginError("L3 sandbox plugin source exceeds 32 KB limit.")
        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "-I",
            "-c",
            _SANDBOX_RUNNER_CODE,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env={},
        )
        req_bytes = json.dumps(
            {"source": plugin_source, "function": function_name, "payload": payload},
            ensure_ascii=False,
        ).encode("utf-8")

        try:
            stdout, stderr = await asyncio.wait_for(proc.communicate(req_bytes), timeout=self.timeout_seconds)
        except TimeoutError as exc:
            proc.kill()
            await proc.wait()
            raise PluginSandboxTimeoutError(
                f"L3 sandbox plugin timed out after {self.timeout_seconds}s"
            ) from exc

        if proc.returncode != 0:
            err_msg = stderr.decode("utf-8", errors="replace").strip()
            raise PluginError(f"L3 sandbox plugin crashed (exit={proc.returncode}): {err_msg}")

        data = json.loads(stdout.decode("utf-8"))
        return data.get("result")
