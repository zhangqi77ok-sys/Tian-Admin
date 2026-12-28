"""Governance endpoints: SoD Rules, Temporary Delegations, and One-Click Offboarding."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession
from tian_auth_sdk.context import TenantContext

from iam_service.api.deps import (
    IAMContainer,
    ensure_permission,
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
    ctx: TenantContext | None = Depends(
        require_permission("iam:sod:create", "iam:governance:manage")
    ),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
    actor_id: str = Depends(get_actor_id),
) -> SoDRuleOut:
    ensure_same_root(ctx, payload.root_tenant_id, detail="禁止为其他集团创建 SoD 规则")
    rule = await container.governance_service.create_sod_rule(
        session, payload, actor_id=actor_id
    )
    return SoDRuleOut.model_validate(rule)


@router.get("/sod-rules", response_model=list[SoDRuleOut])
async def list_sod_rules(
    root_tenant_id: str = Query(...),
    ctx: TenantContext | None = Depends(require_permission("iam:governance:manage")),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> list[SoDRuleOut]:
    # SoD 规则暴露职责分离防线，须治理权限且只能读本集团
    ensure_same_root(ctx, root_tenant_id, detail="禁止跨集团查看 SoD 规则")
    rules = await container.governance_service.list_sod_rules(session, root_tenant_id)
    return [SoDRuleOut.model_validate(r) for r in rules]


@router.get("/delegations", response_model=list[DelegationOut])
async def list_delegations(
    tenant_id: str | None = Query(default=None),
    root_tenant_id: str | None = Query(default=None),
    delegatee_id: str | None = Query(default=None),
    ctx: TenantContext | None = Depends(require_permission("iam:governance:manage")),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> list[DelegationOut]:
    # 代理关系暴露权限借用链，须治理权限且强制锁定本集团
    scoped_root = resolve_scoped_root_tenant_id(ctx, root_tenant_id)
    if tenant_id:
        await ensure_tenant_same_root(
            container, session, ctx, tenant_id, detail="禁止跨集团查看代理关系"
        )
    delegations = await container.governance_service.list_delegations(
        session,
        tenant_id=tenant_id,
        root_tenant_id=scoped_root,
        delegatee_id=delegatee_id,
    )
    return [DelegationOut.model_validate(d) for d in delegations]


@router.post("/delegations", response_model=DelegationOut, status_code=201)
async def create_delegation(
    payload: DelegationCreate,
    ctx: TenantContext | None = Depends(get_optional_actor_ctx),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
    actor_id: str = Depends(get_actor_id),
) -> DelegationOut:
    if ctx is not None and not is_platform_superadmin(ctx):
        tenant = await container.tenant_service.get_tenant(session, payload.tenant_id)
        ensure_same_root(ctx, tenant.root_tenant_id, detail="禁止跨集团创建代理")
        if payload.delegator_id == ctx.user_id:
            await ensure_permission(
                container, session, ctx, "iam:delegation:create", "iam:governance:manage"
            )
        else:
            # Delegating someone else's authority is a governance action.
            await ensure_permission(container, session, ctx, "iam:governance:manage")
    elif ctx is None:
        await ensure_permission(container, session, ctx, "iam:governance:manage")
    delegation = await container.governance_service.create_delegation(
        session, payload, actor_id=actor_id
    )
    return DelegationOut.model_validate(delegation)


@router.delete("/delegations/{delegation_id}", response_model=DelegationOut)
async def revoke_delegation(
    delegation_id: str,
    _ctx: TenantContext | None = Depends(
        require_permission("iam:delegation:revoke", "iam:governance:manage")
    ),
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
    ctx: TenantContext | None = Depends(
        require_permission("iam:user:offboard", "iam:user:manage", "iam:governance:manage")
    ),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
    actor_id: str = Depends(get_actor_id),
) -> OffboardResponse:
    if ctx is not None and not is_platform_superadmin(ctx):
        target = await container.org_service.get_user(session, user_id)
        if target.is_super_admin:
            raise HTTPException(status_code=403, detail="禁止离职平台超级管理员")
        ensure_same_root(ctx, target.root_tenant_id, detail="禁止离职其他集团用户")
        # Actor identity comes from the signed ctx, never the request body.
        payload = payload.model_copy(update={"actor_id": ctx.user_id})
    if payload.actor_id is None:
        payload = payload.model_copy(update={"actor_id": actor_id})
    return await container.governance_service.offboard_user(session, user_id, payload)
