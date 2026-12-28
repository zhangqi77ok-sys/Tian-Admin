"""Hierarchical Menu Management and User-Authorized Sidebar Tree endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession
from tian_auth_sdk.context import TenantContext

from iam_service.api.deps import (
    IAMContainer,
    ensure_authenticated_or_dev,
    get_container,
    get_optional_actor_ctx,
    get_session,
    require_actor_ctx,
    require_platform_superadmin,
)
from iam_service.schemas.system import MenuCreate, MenuOut, MenuUpdate

router = APIRouter(prefix="/api/v1/menus", tags=["menus"])


@router.get("", response_model=list[MenuOut])
async def list_menus(
    tree: bool = Query(default=True),
    ctx: TenantContext | None = Depends(get_optional_actor_ctx),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> list[MenuOut]:
    ensure_authenticated_or_dev(ctx)
    return await container.menu_service.list_menus(session, tree=tree)


@router.get("/my-tree", response_model=list[MenuOut])
async def get_my_menu_tree(
    include_buttons: bool = Query(default=False),
    ctx: TenantContext = Depends(require_actor_ctx),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> list[MenuOut]:
    """Return the visible, authorized menu tree for the authenticated user (full tree for Super Admin)."""
    return await container.menu_service.get_my_menu_tree(
        session,
        user_id=ctx.user_id,
        effective_tenant_id=ctx.effective_tenant_id,
        include_buttons=include_buttons,
    )


@router.post("", response_model=MenuOut, status_code=201)
async def create_menu(
    payload: MenuCreate,
    _ctx: TenantContext = Depends(require_platform_superadmin),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> MenuOut:
    menu = await container.menu_service.create_menu(session, payload)
    return MenuOut.model_validate(menu)


@router.put("/{menu_id}", response_model=MenuOut)
async def update_menu(
    menu_id: str,
    payload: MenuUpdate,
    _ctx: TenantContext = Depends(require_platform_superadmin),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> MenuOut:
    menu = await container.menu_service.update_menu(session, menu_id, payload)
    return MenuOut.model_validate(menu)


@router.delete("/{menu_id}")
async def delete_menu(
    menu_id: str,
    _ctx: TenantContext = Depends(require_platform_superadmin),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> dict[str, str]:
    await container.menu_service.delete_menu(session, menu_id)
    return {"id": menu_id, "status": "DELETED"}
