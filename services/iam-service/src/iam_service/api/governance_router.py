"""Governance endpoints: SoD Rules, Temporary Delegations, and One-Click Offboarding."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from iam_service.api.deps import IAMContainer, get_actor_id, get_container, get_session
from iam_service.schemas.governance import (
    DelegationCreate,
    DelegationOut,
    OffboardRequest,
    OffboardResponse,
    SoDRuleCreate,
    SoDRuleOut,
)

router = APIRouter(prefix="/api/v1/governance", tags=["governance"])


@router.post("/sod-rules", response_model=SoDRuleOut, status_code=201)
async def create_sod_rule(
    payload: SoDRuleCreate,
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
    actor_id: str = Depends(get_actor_id),
) -> SoDRuleOut:
    rule = await container.governance_service.create_sod_rule(
        session, payload, actor_id=actor_id
    )
    return SoDRuleOut.model_validate(rule)


@router.get("/sod-rules", response_model=list[SoDRuleOut])
async def list_sod_rules(
    root_tenant_id: str = Query(...),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> list[SoDRuleOut]:
    rules = await container.governance_service.list_sod_rules(session, root_tenant_id)
    return [SoDRuleOut.model_validate(r) for r in rules]


@router.get("/delegations", response_model=list[DelegationOut])
async def list_delegations(
    tenant_id: str | None = Query(default=None),
    root_tenant_id: str | None = Query(default=None),
    delegatee_id: str | None = Query(default=None),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> list[DelegationOut]:
    delegations = await container.governance_service.list_delegations(
        session,
        tenant_id=tenant_id,
        root_tenant_id=root_tenant_id,
        delegatee_id=delegatee_id,
    )
    return [DelegationOut.model_validate(d) for d in delegations]


@router.post("/delegations", response_model=DelegationOut, status_code=201)
async def create_delegation(
    payload: DelegationCreate,
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
    actor_id: str = Depends(get_actor_id),
) -> DelegationOut:
    delegation = await container.governance_service.create_delegation(
        session, payload, actor_id=actor_id
    )
    return DelegationOut.model_validate(delegation)


@router.delete("/delegations/{delegation_id}", response_model=DelegationOut)
async def revoke_delegation(
    delegation_id: str,
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
    actor_id: str = Depends(get_actor_id),
) -> DelegationOut:
    delegation = await container.governance_service.revoke_delegation(
        session, delegation_id, actor_id=actor_id
    )
    return DelegationOut.model_validate(delegation)


@router.post("/users/{user_id}/offboard", response_model=OffboardResponse)
async def offboard_user(
    user_id: str,
    payload: OffboardRequest,
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
    actor_id: str = Depends(get_actor_id),
) -> OffboardResponse:
    if payload.actor_id is None:
        payload = payload.model_copy(update={"actor_id": actor_id})
    return await container.governance_service.offboard_user(session, user_id, payload)
