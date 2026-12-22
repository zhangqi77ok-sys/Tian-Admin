"""Full-Chain Distributed Trace Collector & Explorer endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from iam_service.api.deps import IAMContainer, get_container, get_session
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
    container: IAMContainer = Depends(get_container),
) -> dict[str, Any]:
    """Search and list recent distributed traces for the Full-Chain Trace Explorer."""
    items = container.trace_store.list_traces(
        tenant_id=tenant_id,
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
) -> dict[str, Any]:
    """Return reconstructed trace waterfall plus correlated tamper-evident AuditLogs."""
    waterfall = container.trace_store.get_trace(trace_id)
    audit_entries = await container.audit_service.list_logs_by_trace(session, trace_id)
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
