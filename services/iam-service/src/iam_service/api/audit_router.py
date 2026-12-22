"""Tamper-evident Audit Log query and SHA-256 hash-chain verification endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from iam_service.api.deps import IAMContainer, get_container, get_session
from iam_service.schemas.audit import AuditChainVerifyResponse, AuditLogOut

router = APIRouter(prefix="/api/v1/audit", tags=["audit"])


@router.get("/logs", response_model=list[AuditLogOut])
async def list_audit_logs(
    tenant_id: str = Query(...),
    limit: int = Query(default=100, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> list[AuditLogOut]:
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
) -> AuditChainVerifyResponse:
    return await container.audit_service.verify_audit_chain(session, tenant_id)
