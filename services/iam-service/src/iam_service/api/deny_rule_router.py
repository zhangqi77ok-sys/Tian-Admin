"""REST API for Explicit Deny Override data-permission rules (ROLE / POSITION / USER)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from tian_auth_sdk.context import TenantContext

from iam_service.api.deps import (
    IAMContainer,
    ensure_same_root,
    ensure_tenant_same_root,
    get_container,
    get_session,
    is_platform_superadmin,
    require_permission,
)
from iam_service.exceptions import IAMError, NotFoundError
from iam_service.models.data_deny import DataDenyRule
from iam_service.models.rbac import UserRole
from iam_service.models.system import UserPosition
from iam_service.models.tenant import Tenant

router = APIRouter(prefix="/api/v1/governance/deny-rules", tags=["governance-deny-rules"])

VALID_SUBJECT_TYPES = {"ROLE", "POSITION", "USER"}
VALID_RULE_TYPES = {"ROW_SCOPE", "FIELD", "CONDITION"}


class DataDenyRuleCreate(BaseModel):
    tenant_id: str
    subject_type: str = Field(description="ROLE | POSITION | USER")
    subject_id: str
    module_key: str = Field(default="*", max_length=64)
    rule_type: str = Field(default="ROW_SCOPE", description="ROW_SCOPE | FIELD | CONDITION")
    target_spec: dict[str, Any] = Field(default_factory=dict)
    reason: str | None = None
    expires_at: datetime | None = None
    is_enabled: bool = True


class DataDenyRuleUpdate(BaseModel):
    module_key: str | None = None
    rule_type: str | None = None
    target_spec: dict[str, Any] | None = None
    reason: str | None = None
    expires_at: datetime | None = None
    is_enabled: bool | None = None


class DataDenyRuleOut(BaseModel):
    id: str
    tenant_id: str
    root_tenant_id: str
    subject_type: str
    subject_id: str
    module_key: str
    rule_type: str
    target_spec: dict[str, Any]
    reason: str | None
    expires_at: datetime | None
    is_enabled: bool
    created_at: datetime


def _to_out(r: DataDenyRule) -> DataDenyRuleOut:
    return DataDenyRuleOut(
        id=r.id,
        tenant_id=r.tenant_id,
        root_tenant_id=r.root_tenant_id,
        subject_type=r.subject_type,
        subject_id=r.subject_id,
        module_key=r.module_key,
        rule_type=r.rule_type,
        target_spec=r.target_spec or {},
        reason=r.reason,
        expires_at=r.expires_at,
        is_enabled=r.is_enabled,
        created_at=r.created_at,
    )


async def _bump_affected_users(
    session: AsyncSession,
    container: IAMContainer,
    subject_type: str,
    subject_id: str,
    root_tenant_id: str,
) -> None:
    if subject_type == "USER":
        await container.rbac_compiler.bump_perm_version(session, subject_id, root_tenant_id)
    elif subject_type == "ROLE":
        uids = list(
            (await session.execute(select(UserRole.user_id).where(UserRole.role_id == subject_id)))
            .scalars()
            .all()
        )
        for uid in set(uids):
            await container.rbac_compiler.bump_perm_version(session, uid, root_tenant_id)
    elif subject_type == "POSITION":
        uids = list(
            (
                await session.execute(
                    select(UserPosition.user_id).where(UserPosition.position_id == subject_id)
                )
            )
            .scalars()
            .all()
        )
        for uid in set(uids):
            await container.rbac_compiler.bump_perm_version(session, uid, root_tenant_id)


@router.get("", response_model=list[DataDenyRuleOut])
async def list_deny_rules(
    subject_type: str | None = Query(default=None),
    subject_id: str | None = Query(default=None),
    module_key: str | None = Query(default=None),
    tenant_id: str | None = Query(default=None),
    ctx: TenantContext | None = Depends(require_permission("iam:governance:manage")),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> list[DataDenyRuleOut]:
    # deny 规则暴露数据限制防线，须治理权限且强制锁定本集团
    if tenant_id:
        await ensure_tenant_same_root(
            container, session, ctx, tenant_id, detail="禁止跨集团查看数据限制规则"
        )
    stmt = select(DataDenyRule).order_by(DataDenyRule.created_at.desc())
    if ctx is not None and not is_platform_superadmin(ctx):
        stmt = stmt.where(DataDenyRule.root_tenant_id == ctx.root_tenant_id)
    if subject_type:
        stmt = stmt.where(DataDenyRule.subject_type == subject_type.upper())
    if subject_id:
        stmt = stmt.where(DataDenyRule.subject_id == subject_id)
    if module_key:
        stmt = stmt.where(DataDenyRule.module_key == module_key)
    if tenant_id:
        stmt = stmt.where(DataDenyRule.tenant_id == tenant_id)
    rows = list((await session.execute(stmt)).scalars().all())
    return [_to_out(r) for r in rows]


@router.post("", response_model=DataDenyRuleOut, status_code=status.HTTP_201_CREATED)
async def create_deny_rule(
    payload: DataDenyRuleCreate,
    ctx: TenantContext | None = Depends(require_permission("iam:governance:manage")),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> DataDenyRuleOut:
    stype = payload.subject_type.upper()
    rtype = payload.rule_type.upper()
    if stype not in VALID_SUBJECT_TYPES:
        raise IAMError(f"不支持的主体类型: {stype}", code="INVALID_SUBJECT_TYPE", status_code=400)
    if rtype not in VALID_RULE_TYPES:
        raise IAMError(f"不支持的规则类型: {rtype}", code="INVALID_RULE_TYPE", status_code=400)
    tenant = await session.get(Tenant, payload.tenant_id)
    if tenant is None:
        raise NotFoundError("租户不存在")
    ensure_same_root(ctx, tenant.root_tenant_id, detail="禁止为其他集团创建数据限制规则")

    rule = DataDenyRule(
        tenant_id=tenant.id,
        root_tenant_id=tenant.root_tenant_id,
        subject_type=stype,
        subject_id=payload.subject_id,
        module_key=payload.module_key or "*",
        rule_type=rtype,
        target_spec=payload.target_spec,
        reason=payload.reason,
        expires_at=payload.expires_at,
        is_enabled=payload.is_enabled,
    )
    session.add(rule)
    await session.flush()
    await _bump_affected_users(session, container, stype, payload.subject_id, tenant.root_tenant_id)
    await container.audit_service.append_log(
        session,
        tenant_id=tenant.id,
        root_tenant_id=tenant.root_tenant_id,
        actor_id="system",
        action="DENY_RULE_CREATE",
        resource_type="DATA_DENY_RULE",
        resource_id=rule.id,
        after_snapshot={
            "subject_type": stype,
            "subject_id": payload.subject_id,
            "rule_type": rtype,
            "module_key": rule.module_key,
            "target_spec": rule.target_spec,
        },
    )
    return _to_out(rule)


@router.put("/{rule_id}", response_model=DataDenyRuleOut)
async def update_deny_rule(
    rule_id: str,
    payload: DataDenyRuleUpdate,
    ctx: TenantContext | None = Depends(require_permission("iam:governance:manage")),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> DataDenyRuleOut:
    rule = await session.get(DataDenyRule, rule_id)
    if rule is None:
        raise NotFoundError("数据限制规则不存在")
    ensure_same_root(ctx, rule.root_tenant_id, detail="禁止修改其他集团数据限制规则")
    if payload.module_key is not None:
        rule.module_key = payload.module_key
    if payload.rule_type is not None:
        rtype = payload.rule_type.upper()
        if rtype not in VALID_RULE_TYPES:
            raise IAMError(f"不支持的规则类型: {rtype}", code="INVALID_RULE_TYPE", status_code=400)
        rule.rule_type = rtype
    if payload.target_spec is not None:
        rule.target_spec = payload.target_spec
    if payload.reason is not None:
        rule.reason = payload.reason
    if payload.expires_at is not None:
        rule.expires_at = payload.expires_at
    if payload.is_enabled is not None:
        rule.is_enabled = payload.is_enabled
    await session.flush()
    await _bump_affected_users(
        session, container, rule.subject_type, rule.subject_id, rule.root_tenant_id
    )
    await container.audit_service.append_log(
        session,
        tenant_id=rule.tenant_id,
        root_tenant_id=rule.root_tenant_id,
        actor_id="system",
        action="DENY_RULE_UPDATE",
        resource_type="DATA_DENY_RULE",
        resource_id=rule.id,
        after_snapshot={"is_enabled": rule.is_enabled, "target_spec": rule.target_spec},
    )
    return _to_out(rule)


@router.delete("/{rule_id}")
async def delete_deny_rule(
    rule_id: str,
    ctx: TenantContext | None = Depends(require_permission("iam:governance:manage")),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> dict[str, Any]:
    rule = await session.get(DataDenyRule, rule_id)
    if rule is None:
        raise NotFoundError("数据限制规则不存在")
    ensure_same_root(ctx, rule.root_tenant_id, detail="禁止删除其他集团数据限制规则")
    stype, sid, tid, rtid = rule.subject_type, rule.subject_id, rule.tenant_id, rule.root_tenant_id
    await session.delete(rule)
    await session.flush()
    await _bump_affected_users(session, container, stype, sid, rtid)
    await container.audit_service.append_log(
        session,
        tenant_id=tid,
        root_tenant_id=rtid,
        actor_id="system",
        action="DENY_RULE_DELETE",
        resource_type="DATA_DENY_RULE",
        resource_id=rule_id,
        after_snapshot={"subject_type": stype, "subject_id": sid},
    )
    return {"deleted": True, "id": rule_id}
