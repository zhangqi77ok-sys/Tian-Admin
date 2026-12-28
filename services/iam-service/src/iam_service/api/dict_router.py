"""字典管理与翻译接口：读端点供前端缓存/翻译，写端点须持有 iam:dict:* 权限。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession
from tian_auth_sdk.context import TenantContext

from iam_service.api.deps import (
    IAMContainer,
    ensure_authenticated_or_dev,
    get_container,
    get_optional_actor_ctx,
    get_session,
    require_permission,
)
from iam_service.schemas.system import (
    DictItemCreate,
    DictItemOut,
    DictItemUpdate,
    DictTranslateRequest,
    DictTranslateResponse,
    DictTypeCreate,
    DictTypeOut,
    DictTypeUpdate,
)

router = APIRouter(prefix="/api/v1/dicts", tags=["dictionaries"])


@router.get("/types", response_model=list[DictTypeOut])
async def list_dict_types(
    code: str | None = Query(default=None),
    name: str | None = Query(default=None),
    status: str | None = Query(default=None),
    ctx: TenantContext | None = Depends(get_optional_actor_ctx),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> list[DictTypeOut]:
    ensure_authenticated_or_dev(ctx)
    rows = await container.dict_service.list_types(
        session, code=code, name=name, status=status
    )
    return [DictTypeOut.model_validate(r) for r in rows]


@router.post("/types", response_model=DictTypeOut, status_code=201)
async def create_dict_type(
    payload: DictTypeCreate,
    _ctx: TenantContext | None = Depends(
        require_permission("iam:dict:create", "iam:dict:manage")
    ),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> DictTypeOut:
    dt = await container.dict_service.create_type(session, payload)
    return DictTypeOut.model_validate(dt)


@router.put("/types/{type_id}", response_model=DictTypeOut)
async def update_dict_type(
    type_id: str,
    payload: DictTypeUpdate,
    _ctx: TenantContext | None = Depends(
        require_permission("iam:dict:update", "iam:dict:manage")
    ),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> DictTypeOut:
    dt = await container.dict_service.update_type(session, type_id, payload)
    return DictTypeOut.model_validate(dt)


@router.delete("/types/{type_id}")
async def delete_dict_type(
    type_id: str,
    _ctx: TenantContext | None = Depends(
        require_permission("iam:dict:delete", "iam:dict:manage")
    ),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> dict[str, str]:
    await container.dict_service.delete_type(session, type_id)
    return {"id": type_id, "status": "DELETED"}


@router.get("/items", response_model=list[DictItemOut])
async def list_dict_items(
    type_code: str = Query(...),
    tree: bool = Query(default=False),
    ctx: TenantContext | None = Depends(get_optional_actor_ctx),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> list[DictItemOut]:
    ensure_authenticated_or_dev(ctx)
    return await container.dict_service.list_items(
        session, type_code=type_code, tree=tree
    )


@router.post("/items", response_model=DictItemOut, status_code=201)
async def create_dict_item(
    payload: DictItemCreate,
    _ctx: TenantContext | None = Depends(
        require_permission("iam:dict:create", "iam:dict:manage")
    ),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> DictItemOut:
    item = await container.dict_service.create_item(session, payload)
    return DictItemOut.model_validate(item)


@router.put("/items/{item_id}", response_model=DictItemOut)
async def update_dict_item(
    item_id: str,
    payload: DictItemUpdate,
    _ctx: TenantContext | None = Depends(
        require_permission("iam:dict:update", "iam:dict:manage")
    ),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> DictItemOut:
    item = await container.dict_service.update_item(session, item_id, payload)
    return DictItemOut.model_validate(item)


@router.delete("/items/{item_id}")
async def delete_dict_item(
    item_id: str,
    _ctx: TenantContext | None = Depends(
        require_permission("iam:dict:delete", "iam:dict:manage")
    ),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> dict[str, str]:
    await container.dict_service.delete_item(session, item_id)
    return {"id": item_id, "status": "DELETED"}


@router.get("/map")
async def get_dict_map(
    ctx: TenantContext | None = Depends(get_optional_actor_ctx),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> dict[str, dict[str, dict[str, Any]]]:
    """返回 `{type_code: {value: {label, tag_color, parent_id}}}`，供前端缓存。"""
    ensure_authenticated_or_dev(ctx)
    return await container.dict_service.get_dict_map(session)


@router.post("/translate", response_model=DictTranslateResponse)
async def translate_dict_values(
    payload: DictTranslateRequest,
    ctx: TenantContext | None = Depends(get_optional_actor_ctx),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> DictTranslateResponse:
    """把 `[{type_code, value}]` 批量翻译为中文展示标签与标签颜色。"""
    ensure_authenticated_or_dev(ctx)
    return await container.dict_service.translate_batch(session, payload)
