"""全链路分布式追踪采集与查询端点。

追踪含跨服务调用路径、租户与用户标识，属敏感读：查询须持有
iam:monitor:trace，且非平台操作者只能看本集团追踪（列表强制按
本集团 root 过滤，详情跨集团按不存在处理，避免存在性探测）。
span 上报走内部端点，由服务鉴权中间件把关。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession
from tian_auth_sdk.context import TenantContext

from iam_service.api.deps import (
    IAMContainer,
    get_container,
    get_session,
    is_platform_superadmin,
    require_permission,
)
from iam_service.exceptions import NotFoundError, ValidationError
from iam_service.schemas.audit import AuditLogOut

router = APIRouter(tags=["traces"])


@router.post("/internal/v1/traces/spans")
async def ingest_trace_spans(
    payload: dict[str, Any] | list[dict[str, Any]] = Body(...),
    container: IAMContainer = Depends(get_container),
) -> dict[str, int]:
    """Ingest a single SpanRecord, a list of SpanRecords, or `{"spans": [...]}` into trace_store."""
    if isinstance(payload, list):
        raw_spans = payload
    elif isinstance(payload, dict):
        if "spans" in payload and isinstance(payload["spans"], list):
            raw_spans = payload["spans"]
        else:
            raw_spans = [payload]
    else:
        raise ValidationError("Invalid span ingestion payload.")

    try:
        ingested = container.trace_store.ingest_batch(raw_spans)
    except Exception as exc:
        raise ValidationError(f"Invalid SpanRecord payload: {exc}") from exc

    return {"ingested": ingested}


@router.get("/api/v1/traces")
async def list_traces(
    trace_id: str | None = Query(default=None),
    tenant_id: str | None = Query(default=None),
    service_name: str | None = Query(default=None),
    status: str | None = Query(default=None),
    min_duration_ms: float | None = Query(default=None, ge=0.0),
    db_shard_key: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=500),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
    ctx: TenantContext | None = Depends(require_permission("iam:monitor:trace")),
) -> dict[str, Any]:
    """查询最近的分布式追踪；非平台操作者强制锁定本集团。"""
    scoped_tenant_id = tenant_id
    if ctx is not None and not is_platform_superadmin(ctx):
        if tenant_id is None:
            # 未指定租户时按本集团 root 过滤，不枚举其他集团追踪
            scoped_tenant_id = ctx.root_tenant_id
        elif tenant_id != ctx.root_tenant_id:
            # 指定子租户时校验其 root 与操作者同集团
            try:
                tenant = await container.tenant_service.get_tenant(session, tenant_id)
            except NotFoundError as exc:
                raise HTTPException(
                    status_code=403, detail="禁止跨集团访问其他租户数据"
                ) from exc
            if tenant.root_tenant_id != ctx.root_tenant_id:
                raise HTTPException(status_code=403, detail="禁止跨集团访问其他租户数据")
    items = container.trace_store.list_traces(
        tenant_id=scoped_tenant_id,
        service_name=service_name,
        status=status,
        min_duration_ms=min_duration_ms,
        trace_id=trace_id,
        db_shard_key=db_shard_key,
        limit=limit,
    )
    return {"items": items, "total": len(items)}


@router.get("/api/v1/traces/{trace_id}")
async def get_trace_waterfall(
    trace_id: str,
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
    ctx: TenantContext | None = Depends(require_permission("iam:monitor:trace")),
) -> dict[str, Any]:
    """返回追踪瀑布图与关联审计日志；非平台操作者只能看本集团追踪。"""
    waterfall = container.trace_store.get_trace(trace_id)
    audit_entries = await container.audit_service.list_logs_by_trace(session, trace_id)
    if ctx is not None and not is_platform_superadmin(ctx):
        # 关联审计只保留本集团；span 与审计均不属于本集团时按不存在处理
        audit_entries = [
            e for e in audit_entries if e.root_tenant_id == ctx.root_tenant_id
        ]
        span_roots = {
            s.get("root_tenant_id")
            for s in (waterfall or {}).get("spans", [])
            if s.get("root_tenant_id")
        }
        if waterfall is not None and ctx.root_tenant_id not in span_roots:
            waterfall = None
            if not audit_entries:
                raise NotFoundError(f"Trace '{trace_id}' not found.")
    dict_map = await container.dict_service.get_dict_map(session)
    serialized_audits = []
    for entry in audit_entries:
        item = AuditLogOut.model_validate(entry)
        item.action_label, _ = container.dict_service.translate_from_map(
            dict_map, "audit_action", entry.action
        )
        item.actor_type_label, _ = container.dict_service.translate_from_map(
            dict_map, "actor_type", entry.actor_type
        )
        serialized_audits.append(item.model_dump(mode="json"))

    if waterfall is None and not serialized_audits:
        raise NotFoundError(f"Trace '{trace_id}' not found.")

    if waterfall is None:
        return {
            "trace_id": trace_id,
            "start_time_ms": 0.0,
            "total_duration_ms": 0.0,
            "status": "OK",
            "services": [],
            "shards": [],
            "span_count": 0,
            "root_cause_span": None,
            "spans": [],
            "audit_logs": serialized_audits,
        }

    return {
        **waterfall,
        "audit_logs": serialized_audits,
    }
