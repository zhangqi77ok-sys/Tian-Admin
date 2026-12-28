"""Tenant hierarchy, subtree drill-down, SaaS package flags, and role template push-down endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession
from tian_auth_sdk.context import TenantContext

from iam_service.api.deps import (
    IAMContainer,
    ensure_authenticated_or_dev,
    ensure_same_root,
    get_actor_id,
    get_container,
    get_optional_actor_ctx,
    get_session,
    is_platform_superadmin,
    require_permission,
    resolve_scoped_root_tenant_id,
)
from iam_service.exceptions import CrossTenantAccessError, ValidationError
from iam_service.schemas.rbac import RoleOut
from iam_service.schemas.tenant import (
    DrilldownCheckResponse,
    RoleTemplatePushRequest,
    TenantCreate,
    TenantFeatureFlagsUpdate,
    TenantMenusUpdate,
    TenantOut,
)

router = APIRouter(prefix="/api/v1/tenants", tags=["tenants"])


def _enrich_tenant(
    container: IAMContainer,
    dict_map: dict,
    tenant,
    *,
    menu_count: int = 0,
) -> TenantOut:
    item = TenantOut.model_validate(tenant)
    item.tenant_type_label, _ = container.dict_service.translate_from_map(
        dict_map, "tenant_type", tenant.tenant_type
    )
    item.isolation_mode_label, _ = container.dict_service.translate_from_map(
        dict_map, "isolation_mode", tenant.isolation_mode
    )
    item.status_label, _ = container.dict_service.translate_from_map(
        dict_map, "status", tenant.status
    )
    item.menu_count = menu_count
    return item


@router.get("", response_model=list[TenantOut])
async def list_tenants(
    root_tenant_id: str | None = Query(default=None),
    ctx: TenantContext | None = Depends(get_optional_actor_ctx),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> list[TenantOut]:
    ensure_authenticated_or_dev(ctx)
    scoped_root = resolve_scoped_root_tenant_id(ctx, root_tenant_id)
    tenants = await container.tenant_service.list_tenants(
        session, root_tenant_id=scoped_root
    )
    dict_map = await container.dict_service.get_dict_map(session)
    menu_counts = await container.tenant_service.get_menu_counts_for_tenants(
        session, [t.id for t in tenants]
    )
    return [
        _enrich_tenant(container, dict_map, t, menu_count=menu_counts.get(t.id, 0))
        for t in tenants
    ]


@router.post("", response_model=TenantOut, status_code=201)
async def create_tenant(
    payload: TenantCreate,
    ctx: TenantContext | None = Depends(
        require_permission("iam:tenant:create", "iam:tenant:manage")
    ),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
    actor_id: str = Depends(get_actor_id),
) -> TenantOut:
    if ctx is not None and not is_platform_superadmin(ctx):
        if payload.is_platform:
            raise CrossTenantAccessError("仅平台超级管理员可创建平台租户")
        if payload.parent_id is None:
            raise CrossTenantAccessError("仅平台超级管理员可创建顶级集团租户")
        parent = await container.tenant_service.get_tenant(session, payload.parent_id)
        if parent.root_tenant_id != ctx.root_tenant_id:
            raise CrossTenantAccessError("禁止在其他集团下创建子租户")
    tenant = await container.tenant_service.create_tenant(session, payload, actor_id=actor_id)
    dict_map = await container.dict_service.get_dict_map(session)
    return _enrich_tenant(container, dict_map, tenant, menu_count=0)


@router.get("/{tenant_id}", response_model=TenantOut)
async def get_tenant(
    tenant_id: str,
    ctx: TenantContext | None = Depends(get_optional_actor_ctx),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> TenantOut:
    ensure_authenticated_or_dev(ctx)
    tenant = await container.tenant_service.get_tenant(session, tenant_id)
    if ctx is not None and not is_platform_superadmin(ctx) and tenant.root_tenant_id != ctx.root_tenant_id:
        raise CrossTenantAccessError("无权查看其他集团租户信息")
    dict_map = await container.dict_service.get_dict_map(session)
    menu_counts = await container.tenant_service.get_menu_counts_for_tenants(
        session, [tenant.id]
    )
    return _enrich_tenant(
        container, dict_map, tenant, menu_count=menu_counts.get(tenant.id, 0)
    )


@router.get("/{tenant_id}/menus", response_model=dict[str, list[str]])
async def get_tenant_menus(
    tenant_id: str,
    ctx: TenantContext | None = Depends(
        require_permission("iam:tenant:manage", "iam:tenant:update", "iam:tenant:create")
    ),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> dict[str, list[str]]:
    tenant = await container.tenant_service.get_tenant(session, tenant_id)
    ensure_same_root(ctx, tenant.root_tenant_id, detail="禁止跨集团查看租户菜单")
    menu_ids = await container.tenant_service.get_tenant_menu_ids(session, tenant_id)
    return {"menu_ids": menu_ids}


@router.put("/{tenant_id}/menus", response_model=dict[str, list[str]])
async def update_tenant_menus(
    tenant_id: str,
    payload: TenantMenusUpdate,
    ctx: TenantContext | None = Depends(
        require_permission("iam:tenant:update", "iam:tenant:manage")
    ),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
    actor_id: str = Depends(get_actor_id),
) -> dict[str, list[str]]:
    tenant = await container.tenant_service.get_tenant(session, tenant_id)
    ensure_same_root(ctx, tenant.root_tenant_id, detail="禁止修改其他集团租户菜单")
    menu_ids = await container.tenant_service.set_tenant_menus(
        session, tenant_id, payload.menu_ids, actor_id=actor_id
    )
    return {"menu_ids": menu_ids}


@router.get("/{tenant_id}/descendants", response_model=list[TenantOut])
async def list_descendants(
    tenant_id: str,
    include_self: bool = Query(default=True),
    ctx: TenantContext | None = Depends(
        require_permission("iam:tenant:manage", "iam:tenant:update", "iam:tenant:create")
    ),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> list[TenantOut]:
    tenant = await container.tenant_service.get_tenant(session, tenant_id)
    ensure_same_root(ctx, tenant.root_tenant_id, detail="禁止跨集团查看租户子树")
    tenants = await container.tenant_service.list_descendants(
        session, tenant_id, include_self=include_self
    )
    dict_map = await container.dict_service.get_dict_map(session)
    return [_enrich_tenant(container, dict_map, t) for t in tenants]


@router.get("/{tenant_id}/drilldown-check", response_model=DrilldownCheckResponse)
async def check_subtree_drilldown(
    tenant_id: str,
    actor_root_tenant_id: str | None = Query(default=None),
    actor_scope_path: str | None = Query(default=None),
    enforce: bool = Query(default=False),
    ctx: TenantContext | None = Depends(
        require_permission("iam:tenant:drilldown", "iam:tenant:manage")
    ),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> DrilldownCheckResponse:
    # actor 身份只认签名 ctx，查询参数与 ctx 不一致即伪造探测，直接拒绝；
    # 仅无 ctx 的开发模式才回退到查询参数（存量测试口径）。
    if ctx is not None and not is_platform_superadmin(ctx):
        if actor_root_tenant_id and actor_root_tenant_id != ctx.root_tenant_id:
            raise CrossTenantAccessError("禁止伪造其他集团身份做权限校验")
        if actor_scope_path and actor_scope_path.strip("/") != ctx.effective_tenant_path.strip("/"):
            raise CrossTenantAccessError("禁止伪造其他租户作用域做权限校验")
    root_id = (ctx.root_tenant_id if ctx else None) or actor_root_tenant_id
    scope_path = (ctx.effective_tenant_path if ctx else None) or actor_scope_path
    if not root_id or not scope_path:
        raise ValidationError(
            "Provide actor_root_tenant_id and actor_scope_path (or authenticate with Bearer token)."
        )

    allowed, reason, target = await container.tenant_service.verify_subtree_drilldown(
        session,
        actor_root_tenant_id=root_id,
        actor_scope_path=scope_path,
        target_tenant_id=tenant_id,
    )
    if enforce and not allowed:
        raise CrossTenantAccessError(reason)

    return DrilldownCheckResponse(
        allowed=allowed,
        reason=reason,
        actor_scope_path=scope_path,
        target_tenant_id=target.id,
        target_path=target.path,
    )


@router.put("/{tenant_id}/feature-flags", response_model=TenantOut)
async def update_feature_flags(
    tenant_id: str,
    payload: TenantFeatureFlagsUpdate,
    ctx: TenantContext | None = Depends(
        require_permission("iam:tenant:update", "iam:tenant:manage")
    ),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
    actor_id: str = Depends(get_actor_id),
) -> TenantOut:
    existing = await container.tenant_service.get_tenant(session, tenant_id)
    ensure_same_root(ctx, existing.root_tenant_id, detail="禁止修改其他集团租户配置")
    tenant = await container.tenant_service.update_feature_flags(
        session, tenant_id, payload, actor_id=actor_id
    )
    return TenantOut.model_validate(tenant)


@router.post("/{tenant_id}/push-role-template", response_model=list[RoleOut])
async def push_role_template(
    tenant_id: str,
    payload: RoleTemplatePushRequest,
    ctx: TenantContext | None = Depends(
        require_permission("iam:tenant:update", "iam:tenant:manage", "iam:role:manage")
    ),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
    actor_id: str = Depends(get_actor_id),
) -> list[RoleOut]:
    existing = await container.tenant_service.get_tenant(session, tenant_id)
    ensure_same_root(ctx, existing.root_tenant_id, detail="禁止向其他集团推送角色模板")
    roles = await container.tenant_service.push_role_template(
        session, tenant_id, payload, actor_id=actor_id
    )
    out: list[RoleOut] = []
    for role in roles:
        _, perms, scopes = await container.rbac_compiler.get_role_details(session, role.id)
        item = RoleOut.model_validate(role)
        item.permission_codes = perms
        item.data_scopes = scopes
        out.append(item)
    return out
