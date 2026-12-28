"""防篡改审计日志查询与 SHA-256 哈希链校验端点。

审计日志含 before/after 快照，属敏感读：须持有 iam:monitor:audit
（或 iam:governance:manage），且非平台操作者只能查本集团租户。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession
from tian_auth_sdk.context import TenantContext

from iam_service.api.deps import (
    IAMContainer,
    ensure_same_root,
    get_container,
    get_session,
    is_platform_superadmin,
    require_permission,
)
from iam_service.exceptions import NotFoundError
from iam_service.schemas.audit import AuditChainVerifyResponse, AuditLogOut

router = APIRouter(prefix="/api/v1/audit", tags=["audit"])


async def _ensure_tenant_in_scope(
    container: IAMContainer,
    session: AsyncSession,
    ctx: TenantContext | None,
    tenant_id: str,
) -> None:
    """水平越权防线：目标租户的 root 必须与操作者同集团。

    平台超管与显式关闭鉴权的本地开发模式（ctx 为 None）保持原行为；
    非平台操作者查不存在的租户一律 403，避免借存在性差异探测。
    """
    if ctx is None or is_platform_superadmin(ctx):
        return
    try:
        tenant = await container.tenant_service.get_tenant(session, tenant_id)
    except NotFoundError as exc:
        raise HTTPException(status_code=403, detail="禁止跨集团访问其他租户数据") from exc
    ensure_same_root(ctx, tenant.root_tenant_id, detail="禁止跨集团访问其他租户数据")


@router.get("/logs", response_model=list[AuditLogOut])
async def list_audit_logs(
    tenant_id: str = Query(...),
    limit: int = Query(default=100, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
    ctx: TenantContext | None = Depends(
        require_permission("iam:monitor:audit", "iam:governance:manage")
    ),
) -> list[AuditLogOut]:
    await _ensure_tenant_in_scope(container, session, ctx, tenant_id)
    logs = await container.audit_service.list_logs(
        session, tenant_id, limit=limit, offset=offset
    )
    dict_map = await container.dict_service.get_dict_map(session)
    out: list[AuditLogOut] = []
    for entry in logs:
        item = AuditLogOut.model_validate(entry)
        item.action_label, _ = container.dict_service.translate_from_map(
            dict_map, "audit_action", entry.action
        )
        item.actor_type_label, _ = container.dict_service.translate_from_map(
            dict_map, "actor_type", entry.actor_type
        )
        out.append(item)
    return out


@router.get("/verify", response_model=AuditChainVerifyResponse)
async def verify_audit_chain(
    tenant_id: str = Query(...),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
    ctx: TenantContext | None = Depends(
        require_permission("iam:monitor:audit", "iam:governance:manage")
    ),
) -> AuditChainVerifyResponse:
    await _ensure_tenant_in_scope(container, session, ctx, tenant_id)
    return await container.audit_service.verify_audit_chain(session, tenant_id)
