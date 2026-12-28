"""Organizational Position / Post Management and User-Position Binding endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession
from tian_auth_sdk.context import TenantContext

from iam_service.api.deps import (
    IAMContainer,
    ensure_authenticated_or_dev,
    ensure_same_root,
    ensure_tenant_same_root,
    get_container,
    get_optional_actor_ctx,
    get_session,
    is_platform_superadmin,
    require_permission,
    resolve_scoped_root_tenant_id,
)
from iam_service.exceptions import ForbiddenError
from iam_service.schemas.org import UserOut
from iam_service.schemas.system import (
    PositionCreate,
    PositionOut,
    PositionUpdate,
    UserPositionsUpdate,
)

router = APIRouter(prefix="/api/v1", tags=["positions"])


@router.get("/positions", response_model=list[PositionOut])
async def list_positions(
    tenant_id: str | None = Query(default=None),
    root_tenant_id: str | None = Query(default=None),
    status: str | None = Query(default=None),
    ctx: TenantContext | None = Depends(get_optional_actor_ctx),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> list[PositionOut]:
    # 岗位供流程审批人选择器共用：须登录且强制锁定本集团
    ensure_authenticated_or_dev(ctx)
    scoped_root = resolve_scoped_root_tenant_id(ctx, root_tenant_id)
    if tenant_id:
        await ensure_tenant_same_root(
            container, session, ctx, tenant_id, detail="禁止跨集团查看岗位"
        )
    rows = await container.position_service.list_positions(
        session, tenant_id=tenant_id, root_tenant_id=scoped_root, status=status
    )
    dict_map = await container.dict_service.get_dict_map(session)
    out: list[PositionOut] = []
    for row in rows:
        item = PositionOut.model_validate(row)
        item.status_label, _ = container.dict_service.translate_from_map(
            dict_map, "status", row.status
        )
        out.append(item)
    return out


@router.post("/positions", response_model=PositionOut, status_code=201)
async def create_position(
    payload: PositionCreate,
    ctx: TenantContext | None = Depends(
        require_permission(
            "iam:position:create", "iam:position:manage", "iam:org:manage"
        )
    ),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> PositionOut:
    # 非平台管理员只能在本集团内建岗位
    if ctx is not None and not is_platform_superadmin(ctx):
        tenant = await container.tenant_service.get_tenant(session, payload.tenant_id)
        ensure_same_root(ctx, tenant.root_tenant_id, detail="禁止在其他集团创建岗位")
    pos = await container.position_service.create_position(session, payload)
    dict_map = await container.dict_service.get_dict_map(session)
    item = PositionOut.model_validate(pos)
    item.status_label, _ = container.dict_service.translate_from_map(
        dict_map, "status", pos.status
    )
    return item


@router.put("/positions/{position_id}", response_model=PositionOut)
async def update_position(
    position_id: str,
    payload: PositionUpdate,
    ctx: TenantContext | None = Depends(
        require_permission(
            "iam:position:update", "iam:position:manage", "iam:org:manage"
        )
    ),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> PositionOut:
    if ctx is not None and not is_platform_superadmin(ctx):
        target = await container.position_service.get_position(session, position_id)
        ensure_same_root(ctx, target.root_tenant_id, detail="禁止修改其他集团岗位")
    pos = await container.position_service.update_position(session, position_id, payload)
    dict_map = await container.dict_service.get_dict_map(session)
    item = PositionOut.model_validate(pos)
    item.status_label, _ = container.dict_service.translate_from_map(
        dict_map, "status", pos.status
    )
    return item


@router.delete("/positions/{position_id}")
async def delete_position(
    position_id: str,
    ctx: TenantContext | None = Depends(
        require_permission(
            "iam:position:delete", "iam:position:manage", "iam:org:manage"
        )
    ),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> dict[str, str]:
    if ctx is not None and not is_platform_superadmin(ctx):
        target = await container.position_service.get_position(session, position_id)
        ensure_same_root(ctx, target.root_tenant_id, detail="禁止删除其他集团岗位")
    await container.position_service.delete_position(session, position_id)
    return {"id": position_id, "status": "DELETED"}


@router.put("/users/{user_id}/positions", response_model=UserOut)
async def update_user_positions(
    user_id: str,
    payload: UserPositionsUpdate,
    ctx: TenantContext | None = Depends(
        require_permission(
            "iam:position:update",
            "iam:position:manage",
            "iam:org:manage",
            "iam:user:manage",
        )
    ),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> UserOut:
    # 岗位绑定禁止自助变更、跨集团操作或动平台超管
    if ctx is not None and not is_platform_superadmin(ctx):
        target = await container.org_service.get_user(session, user_id)
        if target.is_super_admin or target.username == "admin":
            raise ForbiddenError("禁止修改平台超级管理员岗位")
        ensure_same_root(ctx, target.root_tenant_id, detail="禁止修改其他集团用户岗位")
    pos_ids, pos_names = await container.position_service.set_user_positions(
        session, user_id, payload.position_ids
    )
    user = await container.org_service.get_user(session, user_id)
    dict_map = await container.dict_service.get_dict_map(session)
    role_map = await container.org_service.get_roles_for_users(session, [user.id])
    role_ids, role_names = role_map.get(user.id, ([], []))
    out = UserOut.model_validate(user)
    out.position_ids = pos_ids
    out.position_names = pos_names
    out.role_ids = role_ids
    out.role_names = role_names
    out.user_type_label, _ = container.dict_service.translate_from_map(
        dict_map, "user_type", user.user_type
    )
    out.status_label, _ = container.dict_service.translate_from_map(
        dict_map, "status", user.status
    )
    return out
