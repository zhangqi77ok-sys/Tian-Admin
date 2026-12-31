"""Organization endpoints: Departments, EHS Safety Site Grids, Users, and Safety Certs."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.ext.asyncio import AsyncSession
from tian_auth_sdk.context import TenantContext

from iam_service.api.deps import (
    IAMContainer,
    ensure_authenticated_or_dev,
    ensure_same_root,
    ensure_tenant_same_root,
    get_actor_id,
    get_container,
    get_optional_actor_ctx,
    get_session,
    is_platform_superadmin,
    require_permission,
    resolve_scoped_root_tenant_id,
)
from iam_service.exceptions import CrossTenantAccessError, ForbiddenError
from iam_service.schemas.org import (
    DepartmentCreate,
    DepartmentOut,
    DepartmentUpdate,
    SiteGridCreate,
    SiteGridOut,
    SiteGridUpdate,
    UserCertUpdate,
    UserCreate,
    UserOut,
    UserResetPasswordRequest,
    UserRolesUpdate,
    UserUpdate,
)

router = APIRouter(prefix="/api/v1", tags=["organization"])


@router.post("/departments", response_model=DepartmentOut, status_code=201)
async def create_department(
    payload: DepartmentCreate,
    ctx: TenantContext | None = Depends(
        require_permission("iam:dept:create", "iam:org:manage")
    ),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
    actor_id: str = Depends(get_actor_id),
) -> DepartmentOut:
    # 非平台管理员只能在本集团内建部门
    if ctx is not None and not is_platform_superadmin(ctx):
        tenant = await container.tenant_service.get_tenant(session, payload.tenant_id)
        ensure_same_root(ctx, tenant.root_tenant_id, detail="禁止在其他集团创建部门")
    dept = await container.org_service.create_department(session, payload, actor_id=actor_id)
    return DepartmentOut.model_validate(dept)


@router.get("/departments", response_model=list[DepartmentOut])
async def list_departments(
    tenant_id: str = Query(...),
    ctx: TenantContext | None = Depends(get_optional_actor_ctx),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> list[DepartmentOut]:
    # 部门树供前端选择器共用：不设权限码，但须登录且只能读本集团
    ensure_authenticated_or_dev(ctx)
    await ensure_tenant_same_root(
        container, session, ctx, tenant_id, detail="禁止跨集团查看部门"
    )
    depts = await container.org_service.list_departments(session, tenant_id)
    return [DepartmentOut.model_validate(d) for d in depts]


@router.get("/departments/{dept_id}/subtree", response_model=list[str])
async def resolve_department_subtree(
    dept_id: str,
    tenant_id: str = Query(...),
    ctx: TenantContext | None = Depends(get_optional_actor_ctx),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> list[str]:
    ensure_authenticated_or_dev(ctx)
    await ensure_tenant_same_root(
        container, session, ctx, tenant_id, detail="禁止跨集团查看部门"
    )
    return await container.org_service.resolve_department_subtree(session, tenant_id, [dept_id])


@router.put("/departments/{dept_id}", response_model=DepartmentOut)
async def update_department(
    dept_id: str,
    payload: DepartmentUpdate,
    ctx: TenantContext | None = Depends(
        require_permission("iam:dept:update", "iam:org:manage")
    ),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
    actor_id: str = Depends(get_actor_id),
) -> DepartmentOut:
    if ctx is not None and not is_platform_superadmin(ctx):
        target = await container.org_service.get_department(session, dept_id)
        ensure_same_root(ctx, target.root_tenant_id, detail="禁止修改其他集团部门")
    dept = await container.org_service.update_department(
        session, dept_id, payload, actor_id=actor_id
    )
    return DepartmentOut.model_validate(dept)


@router.delete("/departments/{dept_id}")
async def delete_department(
    dept_id: str,
    ctx: TenantContext | None = Depends(
        require_permission("iam:dept:delete", "iam:org:manage")
    ),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
    actor_id: str = Depends(get_actor_id),
) -> dict[str, str]:
    if ctx is not None and not is_platform_superadmin(ctx):
        target = await container.org_service.get_department(session, dept_id)
        ensure_same_root(ctx, target.root_tenant_id, detail="禁止删除其他集团部门")
    await container.org_service.delete_department(session, dept_id, actor_id=actor_id)
    return {"id": dept_id, "status": "DELETED"}


@router.post("/site-grids", response_model=SiteGridOut, status_code=201)
async def create_site_grid(
    payload: SiteGridCreate,
    ctx: TenantContext | None = Depends(
        require_permission("iam:site_grid:create", "iam:org:manage")
    ),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
    actor_id: str = Depends(get_actor_id),
) -> SiteGridOut:
    # 非平台管理员只能在本集团内建安全网格
    if ctx is not None and not is_platform_superadmin(ctx):
        tenant = await container.tenant_service.get_tenant(session, payload.tenant_id)
        ensure_same_root(ctx, tenant.root_tenant_id, detail="禁止在其他集团创建安全网格")
    site = await container.org_service.create_site_grid(session, payload, actor_id=actor_id)
    return SiteGridOut.model_validate(site)


@router.get("/site-grids", response_model=list[SiteGridOut])
async def list_site_grids(
    tenant_id: str = Query(...),
    ctx: TenantContext | None = Depends(get_optional_actor_ctx),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> list[SiteGridOut]:
    ensure_authenticated_or_dev(ctx)
    await ensure_tenant_same_root(
        container, session, ctx, tenant_id, detail="禁止跨集团查看安全网格"
    )
    sites = await container.org_service.list_site_grids(session, tenant_id)
    return [SiteGridOut.model_validate(s) for s in sites]


@router.get("/site-grids/{site_id}/subtree", response_model=list[str])
async def resolve_site_grid_subtree(
    site_id: str,
    tenant_id: str = Query(...),
    ctx: TenantContext | None = Depends(get_optional_actor_ctx),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> list[str]:
    ensure_authenticated_or_dev(ctx)
    await ensure_tenant_same_root(
        container, session, ctx, tenant_id, detail="禁止跨集团查看安全网格"
    )
    return await container.org_service.resolve_site_grid_subtree(session, tenant_id, [site_id])


@router.put("/site-grids/{grid_id}", response_model=SiteGridOut)
async def update_site_grid(
    grid_id: str,
    payload: SiteGridUpdate,
    ctx: TenantContext | None = Depends(
        require_permission("iam:site_grid:update", "iam:org:manage")
    ),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
    actor_id: str = Depends(get_actor_id),
) -> SiteGridOut:
    if ctx is not None and not is_platform_superadmin(ctx):
        target = await container.org_service.get_site_grid(session, grid_id)
        ensure_same_root(ctx, target.root_tenant_id, detail="禁止修改其他集团安全网格")
    site = await container.org_service.update_site_grid(
        session, grid_id, payload, actor_id=actor_id
    )
    return SiteGridOut.model_validate(site)


@router.delete("/site-grids/{grid_id}")
async def delete_site_grid(
    grid_id: str,
    ctx: TenantContext | None = Depends(
        require_permission("iam:site_grid:delete", "iam:org:manage")
    ),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
    actor_id: str = Depends(get_actor_id),
) -> dict[str, str]:
    if ctx is not None and not is_platform_superadmin(ctx):
        target = await container.org_service.get_site_grid(session, grid_id)
        ensure_same_root(ctx, target.root_tenant_id, detail="禁止删除其他集团安全网格")
    await container.org_service.delete_site_grid(session, grid_id, actor_id=actor_id)
    return {"id": grid_id, "status": "DELETED"}


def _enrich_user(
    container: IAMContainer,
    dict_map: dict,
    pos_map: dict[str, tuple[list[str], list[str]]],
    role_map: dict[str, tuple[list[str], list[str]]],
    user,
) -> UserOut:
    item = UserOut.model_validate(user)
    pos_ids, pos_names = pos_map.get(user.id, ([], []))
    role_ids, role_names = role_map.get(user.id, ([], []))
    item.position_ids = pos_ids
    item.position_names = pos_names
    item.role_ids = role_ids
    item.role_names = role_names
    item.user_type_label, _ = container.dict_service.translate_from_map(
        dict_map, "user_type", user.user_type
    )
    item.status_label, _ = container.dict_service.translate_from_map(
        dict_map, "status", user.status
    )
    return item


@router.get("/users", response_model=list[UserOut])
async def list_users(
    response: Response,
    tenant_id: str | None = Query(default=None),
    root_tenant_id: str | None = Query(default=None),
    keyword: str | None = Query(default=None),
    # 用户随业务量无限增长：默认有界 500（兼容前端选择器），总数走响应头
    limit: int = Query(default=500, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    ctx: TenantContext | None = Depends(get_optional_actor_ctx),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> list[UserOut]:
    ensure_authenticated_or_dev(ctx)
    scoped_root = resolve_scoped_root_tenant_id(ctx, root_tenant_id)
    if tenant_id:
        await ensure_tenant_same_root(
            container, session, ctx, tenant_id, detail="禁止跨集团查看用户"
        )
    users, total = await container.org_service.list_users(
        session,
        tenant_id=tenant_id,
        root_tenant_id=scoped_root,
        keyword=keyword,
        limit=limit,
        offset=offset,
    )
    response.headers["X-Total-Count"] = str(total)
    uids = [u.id for u in users]
    dict_map = await container.dict_service.get_dict_map(session)
    pos_map = await container.position_service.get_positions_for_users(session, uids)
    role_map = await container.org_service.get_roles_for_users(session, uids)
    return [_enrich_user(container, dict_map, pos_map, role_map, u) for u in users]


@router.post("/users", response_model=UserOut, status_code=201)
async def create_user(
    payload: UserCreate,
    ctx: TenantContext | None = Depends(
        require_permission("iam:user:create", "iam:user:manage")
    ),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
    actor_id: str = Depends(get_actor_id),
) -> UserOut:
    # is_super_admin is server-decided: only the platform super admin may mint one.
    if payload.is_super_admin and not is_platform_superadmin(ctx):
        raise HTTPException(status_code=403, detail="仅平台超级管理员可创建超级管理员账号")
    if ctx is not None and not is_platform_superadmin(ctx):
        tenant = await container.tenant_service.get_tenant(session, payload.tenant_id)
        ensure_same_root(ctx, tenant.root_tenant_id, detail="禁止在其他集团创建用户")
    user = await container.org_service.create_user(session, payload, actor_id=actor_id)
    dict_map = await container.dict_service.get_dict_map(session)
    pos_map = await container.position_service.get_positions_for_users(session, [user.id])
    role_map = await container.org_service.get_roles_for_users(session, [user.id])
    return _enrich_user(container, dict_map, pos_map, role_map, user)


@router.get("/users/{user_id}", response_model=UserOut)
async def get_user(
    user_id: str,
    ctx: TenantContext | None = Depends(get_optional_actor_ctx),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> UserOut:
    ensure_authenticated_or_dev(ctx)
    user = await container.org_service.get_user(session, user_id)
    if ctx is not None and not is_platform_superadmin(ctx) and user.root_tenant_id != ctx.root_tenant_id:
        raise CrossTenantAccessError("无权查看其他集团用户信息")
    dict_map = await container.dict_service.get_dict_map(session)
    pos_map = await container.position_service.get_positions_for_users(session, [user.id])
    role_map = await container.org_service.get_roles_for_users(session, [user.id])
    return _enrich_user(container, dict_map, pos_map, role_map, user)


@router.put("/users/{user_id}", response_model=UserOut)
async def update_user(
    user_id: str,
    payload: UserUpdate,
    ctx: TenantContext | None = Depends(
        require_permission("iam:user:update", "iam:user:manage")
    ),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
    actor_id: str = Depends(get_actor_id),
) -> UserOut:
    target = await container.org_service.get_user(session, user_id)
    if not is_platform_superadmin(ctx):
        # Changing the super-admin flag is platform-only, even in dev mode.
        if payload.is_super_admin is not None and payload.is_super_admin != target.is_super_admin:
            raise HTTPException(
                status_code=403, detail="仅平台超级管理员可变更超级管理员标志"
            )
    if ctx is not None and not is_platform_superadmin(ctx):
        if target.is_super_admin or target.username == "admin":
            raise ForbiddenError("禁止修改平台超级管理员账号")
        if target.root_tenant_id != ctx.root_tenant_id:
            raise CrossTenantAccessError("无权修改其他集团用户")
        if payload.tenant_id is not None and payload.tenant_id != target.tenant_id:
            tenant = await container.tenant_service.get_tenant(session, payload.tenant_id)
            ensure_same_root(ctx, tenant.root_tenant_id, detail="禁止将用户迁移到其他集团")
    user = await container.org_service.update_user(
        session, user_id, payload, actor_id=actor_id
    )
    dict_map = await container.dict_service.get_dict_map(session)
    pos_map = await container.position_service.get_positions_for_users(session, [user.id])
    role_map = await container.org_service.get_roles_for_users(session, [user.id])
    return _enrich_user(container, dict_map, pos_map, role_map, user)


@router.post("/users/{user_id}/reset-password")
async def reset_user_password(
    user_id: str,
    payload: UserResetPasswordRequest,
    ctx: TenantContext | None = Depends(
        require_permission("iam:user:reset_password", "iam:user:manage")
    ),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
    actor_id: str = Depends(get_actor_id),
) -> dict:
    if ctx is not None and not is_platform_superadmin(ctx):
        target = await container.org_service.get_user(session, user_id)
        if target.is_super_admin or target.username == "admin":
            raise ForbiddenError("禁止重置平台超级管理员密码")
        ensure_same_root(ctx, target.root_tenant_id, detail="禁止重置其他集团用户密码")
    return await container.org_service.reset_user_password(
        session, user_id, payload.new_password, actor_id=actor_id
    )


@router.put("/users/{user_id}/roles", response_model=UserOut)
async def update_user_roles(
    user_id: str,
    payload: UserRolesUpdate,
    ctx: TenantContext | None = Depends(
        require_permission("iam:user:assign_roles", "iam:user:manage")
    ),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
    actor_id: str = Depends(get_actor_id),
) -> UserOut:
    if ctx is not None and not is_platform_superadmin(ctx):
        target = await container.org_service.get_user(session, user_id)
        if target.is_super_admin or target.username == "admin":
            raise ForbiddenError("禁止修改平台超级管理员角色")
        ensure_same_root(ctx, target.root_tenant_id, detail="禁止修改其他集团用户角色")
    await container.governance_service.set_user_roles(
        session,
        user_id,
        payload.role_ids,
        tenant_id=payload.tenant_id,
        # Grantor identity comes from the signed ctx, never from the request body.
        grantor_user_id=(
            ctx.user_id
            if ctx is not None
            else payload.grantor_user_id or (actor_id if actor_id != "system" else None)
        ),
        # Anti-escalation is server-enforced for non-platform actors; the
        # client flag can only turn it on, never off.
        enforce_anti_escalation=payload.enforce_anti_escalation
        or (ctx is not None and not is_platform_superadmin(ctx)),
    )
    user = await container.org_service.get_user(session, user_id)
    dict_map = await container.dict_service.get_dict_map(session)
    pos_map = await container.position_service.get_positions_for_users(session, [user.id])
    role_map = await container.org_service.get_roles_for_users(session, [user.id])
    return _enrich_user(container, dict_map, pos_map, role_map, user)


@router.put("/users/{user_id}/certs", response_model=UserOut)
async def update_user_certs(
    user_id: str,
    payload: UserCertUpdate,
    ctx: TenantContext | None = Depends(
        require_permission("iam:qual:update", "iam:qual:manage", "iam:user:manage")
    ),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
    actor_id: str = Depends(get_actor_id),
) -> UserOut:
    # 安全证书是 ABAC 资质依据，禁止自助伪造、跨集团篡改或动平台超管
    if ctx is not None and not is_platform_superadmin(ctx):
        target = await container.org_service.get_user(session, user_id)
        if target.is_super_admin or target.username == "admin":
            raise ForbiddenError("禁止修改平台超级管理员证书")
        ensure_same_root(ctx, target.root_tenant_id, detail="禁止修改其他集团用户证书")
    user = await container.org_service.update_user_certs(
        session, user_id, payload, actor_id=actor_id
    )
    dict_map = await container.dict_service.get_dict_map(session)
    pos_map = await container.position_service.get_positions_for_users(session, [user.id])
    role_map = await container.org_service.get_roles_for_users(session, [user.id])
    return _enrich_user(container, dict_map, pos_map, role_map, user)
