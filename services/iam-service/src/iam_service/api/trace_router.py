"""全链路分布式追踪采集与查询端点。

追踪含跨服务调用路径、租户与用户标识，属敏感读：查询须持有
iam:monitor:trace，且非平台操作者只能看本集团追踪（列表强制按
本集团 root 过滤，详情跨集团按不存在处理，避免存在性探测）。

span 上报同样不能信任请求体身份：签名 SYSTEM 上下文（服务间
上报通道）可代任意租户；其余调用方声称的租户/集团/用户与已
验证 ctx 不一致一律拒绝，缺失字段以 ctx 填充，浏览器 Bearer
上报强制标为 frontend CLIENT span，且不得覆盖他人或服务端
的已有 span。批量与单条体积设上限，防撑爆内存追踪库。
"""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession
from tian_auth_sdk.context import ActorType, TenantContext
from tian_auth_sdk.pep import INTERNAL_CONTEXT_HEADER

from iam_service.api.deps import (
    IAMContainer,
    ensure_authenticated_or_dev,
    get_container,
    get_optional_actor_ctx,
    get_session,
    is_platform_superadmin,
    require_permission,
)
from iam_service.exceptions import NotFoundError, ValidationError
from iam_service.schemas.audit import AuditLogOut

router = APIRouter(tags=["traces"])

# 上报上限：服务间导出器单批至多 64 条，前端逐请求 1 条；
# 上限留一倍余量，单条体积防 attributes 塞爆内存库。
_MAX_SPANS_PER_BATCH = 128
_MAX_SPAN_BYTES = 16 * 1024
_MAX_ATTRIBUTE_KEYS = 32


def _bind_span_to_caller(
    container: IAMContainer,
    span: dict[str, Any],
    ctx: TenantContext,
    *,
    signed: bool,
) -> dict[str, Any]:
    """把一条 span 的身份字段绑定到已验证 ctx，声称不一致即拒绝。"""
    claimed = {
        "tenant_id": ctx.effective_tenant_id,
        "root_tenant_id": ctx.root_tenant_id,
        "user_id": ctx.user_id,
    }
    for field, expected in claimed.items():
        value = span.get(field)
        if value is not None and value != expected:
            raise HTTPException(
                status_code=403,
                detail="span 身份字段与已验证上下文不一致，禁止冒充上报",
            )
        span[field] = expected
    span["db_shard_key"] = ctx.db_shard_key
    if not signed:
        # 浏览器上报只能是前端 CLIENT span，不得冒充服务端证据
        span["service_name"] = "frontend"
        span["kind"] = "CLIENT"

    existing = container.trace_store.get_span(
        str(span.get("trace_id") or ""), str(span.get("span_id") or "")
    )
    if existing is not None and (
        existing.service_name != span.get("service_name")
        or existing.user_id not in (None, ctx.user_id)
        or existing.root_tenant_id not in (None, ctx.root_tenant_id)
    ):
        raise HTTPException(
            status_code=403,
            detail="禁止覆盖他人或服务端的已有 span",
        )
    return span


@router.post("/internal/v1/traces/spans")
async def ingest_trace_spans(
    request: Request,
    payload: dict[str, Any] | list[dict[str, Any]] = Body(...),
    container: IAMContainer = Depends(get_container),
    ctx: TenantContext | None = Depends(get_optional_actor_ctx),
) -> dict[str, int]:
    """接收单条、列表或 {"spans": [...]} 形式的 span 上报。

    身份只认已验证 ctx（见模块 docstring）；显式关闭鉴权的
    本地开发模式无 ctx 时保持兼容，但批量与体积上限仍生效。
    """
    ensure_authenticated_or_dev(ctx)
    if isinstance(payload, list):
        raw_spans = payload
    elif isinstance(payload, dict):
        if "spans" in payload and isinstance(payload["spans"], list):
            raw_spans = payload["spans"]
        else:
            raw_spans = [payload]
    else:
        raise ValidationError("Invalid span ingestion payload.")

    if len(raw_spans) > _MAX_SPANS_PER_BATCH:
        raise ValidationError(
            f"单批 span 不得超过 {_MAX_SPANS_PER_BATCH} 条"
        )

    signed = bool(request.headers.get(INTERNAL_CONTEXT_HEADER))
    trusted_system = ctx is not None and ctx.actor_type == ActorType.SYSTEM
    prepared: list[dict[str, Any]] = []
    for item in raw_spans:
        if not isinstance(item, dict):
            raise ValidationError("Invalid SpanRecord payload: span 必须是对象")
        span = dict(item)
        if len(json.dumps(span, ensure_ascii=False).encode("utf-8")) > _MAX_SPAN_BYTES:
            raise ValidationError("单条 span 体积超过上限")
        attributes = span.get("attributes")
        if isinstance(attributes, dict) and len(attributes) > _MAX_ATTRIBUTE_KEYS:
            raise ValidationError("span attributes 键数超过上限")
        if ctx is not None and not trusted_system:
            span = _bind_span_to_caller(container, span, ctx, signed=signed)
        prepared.append(span)

    try:
        ingested = container.trace_store.ingest_batch(prepared)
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
