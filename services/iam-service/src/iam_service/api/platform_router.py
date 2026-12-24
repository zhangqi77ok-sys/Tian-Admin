"""Control-plane Platform Router: Hot-Reload Config, Storage Policies, and L2 Plugins."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request, status
from pydantic import BaseModel, Field
from tian_contracts.config import ConfigScope
from tian_contracts.plugins import PluginManifest, PluginStatus
from tian_contracts.storage import TenantStoragePolicy
from tian_kernel.config_center import ConfigValidationError, DistributedConfigCenter
from tian_kernel.plugins import ModulePluginRegistry
from tian_kernel.storage_router import StorageTopologyRouter

router = APIRouter(prefix="/api/v1/platform", tags=["platform-v2"])


class ConfigPutRequest(BaseModel):
    namespace: str = Field(min_length=1, max_length=64)
    key: str = Field(min_length=1, max_length=128)
    value: Any
    scope: ConfigScope = ConfigScope.GLOBAL
    scope_id: str = "global"
    updated_by: str = "admin"
    reason: str = ""


class ConfigRollbackRequest(BaseModel):
    namespace: str
    key: str
    target_version: int
    scope: ConfigScope = ConfigScope.GLOBAL
    scope_id: str = "global"
    updated_by: str = "admin"


def _get_config_center(request: Request) -> DistributedConfigCenter:
    return request.app.state.config_center


def _get_storage_router(request: Request) -> StorageTopologyRouter:
    return request.app.state.storage_router


def _get_plugin_registry(request: Request) -> ModulePluginRegistry:
    return request.app.state.plugin_registry


@router.put("/config")
async def put_config(body: ConfigPutRequest, request: Request) -> dict[str, Any]:
    center = _get_config_center(request)
    try:
        entry = await center.put(
            body.namespace,
            body.key,
            body.value,
            scope=body.scope,
            scope_id=body.scope_id,
            updated_by=body.updated_by,
            reason=body.reason,
        )
    except ConfigValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return entry.model_dump(mode="json")


@router.get("/config/effective")
async def get_effective_config(
    request: Request,
    namespace: str = Query(...),
    key: str = Query(...),
    service_name: str | None = Query(default=None),
    tenant_id: str | None = Query(default=None),
) -> dict[str, Any]:
    center = _get_config_center(request)
    entry = center.get_effective_entry(namespace, key, service_name=service_name, tenant_id=tenant_id)
    if entry is None:
        raise HTTPException(status_code=404, detail=f"Config {namespace}.{key} not found.")
    return entry.model_dump(mode="json")


@router.post("/config/rollback")
async def rollback_config(body: ConfigRollbackRequest, request: Request) -> dict[str, Any]:
    center = _get_config_center(request)
    try:
        entry = await center.rollback(
            body.namespace,
            body.key,
            body.target_version,
            scope=body.scope,
            scope_id=body.scope_id,
            updated_by=body.updated_by,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return entry.model_dump(mode="json")


@router.put("/storage-policies", status_code=status.HTTP_200_OK)
async def upsert_storage_policy(policy: TenantStoragePolicy, request: Request) -> dict[str, Any]:
    router_obj = _get_storage_router(request)
    router_obj.set_policy(policy)
    center = _get_config_center(request)
    await center.put(
        "storage",
        "tenant_policy",
        policy.model_dump(mode="json"),
        scope=ConfigScope.TENANT,
        scope_id=policy.tenant_id,
        reason="storage topology hot update",
    )
    return policy.model_dump(mode="json")


@router.get("/storage-policies")
async def list_storage_policies(request: Request) -> list[dict[str, Any]]:
    return [p.model_dump(mode="json") for p in _get_storage_router(request).list_policies()]


@router.post("/plugins", status_code=status.HTTP_201_CREATED)
async def register_plugin(manifest: PluginManifest, request: Request) -> dict[str, Any]:
    saved = await _get_plugin_registry(request).register_module(manifest)
    return saved.model_dump(mode="json")


@router.get("/plugins")
async def list_plugins(request: Request, enabled_only: bool = Query(default=False)) -> list[dict[str, Any]]:
    return [
        m.model_dump(mode="json")
        for m in _get_plugin_registry(request).list_modules(enabled_only=enabled_only)
    ]


@router.post("/plugins/{plugin_id}/status")
async def set_plugin_status(plugin_id: str, new_status: PluginStatus, request: Request) -> dict[str, Any]:
    try:
        updated = await _get_plugin_registry(request).set_status(plugin_id, new_status)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return updated.model_dump(mode="json")


@router.get("/plugins/active-topology")
async def active_plugin_topology(request: Request) -> dict[str, Any]:
    reg = _get_plugin_registry(request)
    return {
        "routes": [r.model_dump(mode="json") for r in reg.active_routes()],
        "menus": [m.model_dump(mode="json") for m in reg.active_menus()],
        "permissions": reg.active_permissions(),
    }
