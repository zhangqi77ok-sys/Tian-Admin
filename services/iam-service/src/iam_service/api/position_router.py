"""Organizational Position / Post Management and User-Position Binding endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from iam_service.api.deps import IAMContainer, get_container, get_session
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
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> list[PositionOut]:
    rows = await container.position_service.list_positions(
        session, tenant_id=tenant_id, root_tenant_id=root_tenant_id, status=status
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
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> PositionOut:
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
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> PositionOut:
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
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> dict[str, str]:
    await container.position_service.delete_position(session, position_id)
    return {"id": position_id, "status": "DELETED"}


@router.put("/users/{user_id}/positions", response_model=UserOut)
async def update_user_positions(
    user_id: str,
    payload: UserPositionsUpdate,
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> UserOut:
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
