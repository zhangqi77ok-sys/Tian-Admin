"""轻量级后端模块插件注册中心（Registry + Plugin 模式）。

设计原则（反过度设计）：
1. 不引入复杂的元类/自动扫描魔法，所有插件通过显式 `register()` 声明，启动路径一目了然。
2. 支持通过环境变量 `DISABLED_PLUGINS=lowcode-forms,object-storage` 按需启停非核心插件。
3. 挂载完成后自动暴露 `GET /api/v1/system/plugins` 供平台控制台自省已加载能力。
"""

from __future__ import annotations

import os
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from fastapi import APIRouter, FastAPI


@dataclass(frozen=True)
class BackendPlugin:
    """后端业务/能力插件声明单元。"""

    id: str
    name: str
    routers: Sequence[APIRouter]
    tier: str = "L1_MODULE"  # L0_KERNEL | L1_MODULE | L2_VERTICAL
    version: str = "1.0.0"
    description: str = ""
    enabled: bool = True
    tags: tuple[str, ...] = field(default_factory=tuple)


class BackendPluginRegistry:
    """进程内后端插件注册表，负责按声明顺序挂载路由并提供运行时自省。"""

    def __init__(self) -> None:
        self._plugins: dict[str, BackendPlugin] = {}
        raw_disabled = os.getenv("DISABLED_PLUGINS", "")
        self._disabled_ids: set[str] = {
            item.strip() for item in raw_disabled.split(",") if item.strip()
        }

    def register(self, plugin: BackendPlugin) -> BackendPluginRegistry:
        """注册插件；若重复 ID 则抛出明确异常，防止路由静默覆盖。"""
        if plugin.id in self._plugins:
            raise ValueError(f"Duplicate backend plugin id: {plugin.id}")
        self._plugins[plugin.id] = plugin
        return self

    def is_enabled(self, plugin_id: str) -> bool:
        plugin = self._plugins.get(plugin_id)
        if plugin is None:
            return False
        # L0_KERNEL 内核插件不允许通过环境变量误关，避免系统不可用
        if plugin.tier == "L0_KERNEL":
            return plugin.enabled
        return plugin.enabled and plugin_id not in self._disabled_ids

    def list_plugins(self) -> list[dict[str, Any]]:
        return [
            {
                "id": p.id,
                "name": p.name,
                "tier": p.tier,
                "version": p.version,
                "description": p.description,
                "enabled": self.is_enabled(p.id),
                "router_count": len(p.routers),
            }
            for p in self._plugins.values()
        ]

    def mount_all(self, app: FastAPI, *, expose_introspection: bool = True) -> None:
        """将所有启用状态的插件路由统一挂载到 FastAPI 应用。"""
        for plugin in self._plugins.values():
            if not self.is_enabled(plugin.id):
                continue
            for router in plugin.routers:
                app.include_router(router)

        app.state.backend_plugin_registry = self
        if expose_introspection:

            @app.get("/api/v1/system/plugins", tags=["plugins"])
            async def list_loaded_backend_plugins() -> list[dict[str, Any]]:
                return self.list_plugins()
