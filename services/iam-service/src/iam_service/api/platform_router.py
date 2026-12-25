"""Control-plane Platform Router: Hot-Reload Config, Storage Policies, and L2 Plugins."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field
from iam_service.api.deps import require_platform_superadmin
from tian_contracts.config import ConfigScope
from tian_contracts.plugins import PluginManifest, PluginStatus
from tian_contracts.storage import TenantStoragePolicy
from tian_kernel.config_center import ConfigValidationError, DistributedConfigCenter
from tian_kernel.interceptors import RouteAllowlist, TenantRateLimiter
from tian_kernel.openapi_auth import OpenApiAuthError, OpenAppRegistry
from tian_kernel.plugins import ModulePluginRegistry
from tian_kernel.storage_router import StorageTopologyRouter

# 平台级配置、分片路由与插件管理仅限平台超级管理员访问（垂直越权防线）
router = APIRouter(
    prefix="/api/v1/platform",
    tags=["platform-v2"],
    dependencies=[Depends(require_platform_superadmin)],
)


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
    try:
        router_obj.set_policy(policy)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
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


# ---- Security Governance: Dynamic Allowlist & Per-Tenant Rate Limits ----


class AllowlistUpdateRequest(BaseModel):
    dynamic_paths: list[str] = Field(default_factory=list)
    dynamic_prefixes: list[str] = Field(default_factory=list)


class TenantRateLimitUpsertRequest(BaseModel):
    tenant_id: str = Field(min_length=1, max_length=64)
    rpm: int = Field(ge=1, le=1_000_000)


@router.get("/security/allowlist")
async def get_security_allowlist(request: Request) -> dict[str, list[str]]:
    al: RouteAllowlist = request.app.state.allowlist
    return al.snapshot()


@router.put("/security/allowlist")
async def update_security_allowlist(body: AllowlistUpdateRequest, request: Request) -> dict[str, list[str]]:
    al: RouteAllowlist = request.app.state.allowlist
    try:
        al.set_dynamic(paths=body.dynamic_paths, prefixes=body.dynamic_prefixes)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return al.snapshot()


@router.get("/security/rate-limits")
async def get_rate_limits(request: Request) -> dict[str, Any]:
    rl: TenantRateLimiter = request.app.state.rate_limiter
    return {"default_rpm": rl.default_rpm, "overrides": rl.list_overrides()}


@router.put("/security/rate-limits")
async def upsert_rate_limit(body: TenantRateLimitUpsertRequest, request: Request) -> dict[str, Any]:
    rl: TenantRateLimiter = request.app.state.rate_limiter
    rl.set_tenant_rpm(body.tenant_id, body.rpm)
    return {"default_rpm": rl.default_rpm, "overrides": rl.list_overrides()}


# ---- Third-Party Open Platform (OpenApp AK/SK + OAuth2 client_credentials) ----


class OpenAppCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    tenant_id: str = Field(min_length=1, max_length=64)
    root_tenant_id: str | None = None
    allowed_scopes: list[str] = Field(default_factory=list)
    ip_whitelist: list[str] = Field(default_factory=list)
    rate_limit_rpm: int = Field(default=600, ge=1, le=1_000_000)


class OAuthTokenRequest(BaseModel):
    app_key: str
    app_secret: str
    scopes: list[str] = Field(default_factory=list)


@router.get("/open-apps")
async def list_open_apps(
    request: Request, tenant_id: str | None = Query(default=None)
) -> list[dict[str, Any]]:
    reg: OpenAppRegistry = request.app.state.open_app_registry
    return [a.model_dump(mode="json") for a in reg.list_apps(tenant_id=tenant_id)]


@router.post("/open-apps", status_code=status.HTTP_201_CREATED)
async def create_open_app(body: OpenAppCreateRequest, request: Request) -> dict[str, Any]:
    reg: OpenAppRegistry = request.app.state.open_app_registry
    rec, secret = reg.create_app(
        name=body.name,
        tenant_id=body.tenant_id,
        root_tenant_id=body.root_tenant_id,
        allowed_scopes=body.allowed_scopes,
        ip_whitelist=body.ip_whitelist,
        rate_limit_rpm=body.rate_limit_rpm,
    )
    return {"app": rec.model_dump(mode="json"), "app_secret": secret}


@router.post("/open-apps/{app_key}/toggle")
async def toggle_open_app(
    app_key: str, new_status: str = Query(...), request: Request = None
) -> dict[str, Any]:  # type: ignore[assignment]
    reg: OpenAppRegistry = request.app.state.open_app_registry
    try:
        updated = reg.set_status(app_key, new_status)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return updated.model_dump(mode="json")


@router.post("/open-apps/{app_key}/rotate-secret")
async def rotate_open_app_secret(app_key: str, request: Request) -> dict[str, Any]:
    reg: OpenAppRegistry = request.app.state.open_app_registry
    try:
        new_secret = reg.rotate_secret(app_key)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"app_key": app_key, "app_secret": new_secret}


@router.delete("/open-apps/{app_key}")
async def delete_open_app(app_key: str, request: Request) -> dict[str, Any]:
    reg: OpenAppRegistry = request.app.state.open_app_registry
    if not reg.delete_app(app_key):
        raise HTTPException(status_code=404, detail="OpenApp not found.")
    return {"deleted": True, "app_key": app_key}


@router.post("/open-apps/oauth/token")
async def issue_open_oauth_token(body: OAuthTokenRequest, request: Request) -> dict[str, Any]:
    reg: OpenAppRegistry = request.app.state.open_app_registry
    try:
        return reg.issue_oauth_token(
            app_key=body.app_key,
            app_secret=body.app_secret,
            requested_scopes=body.scopes or None,
        )
    except OpenApiAuthError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.reason) from exc
