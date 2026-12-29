"""FastAPI app for form-service: Dynamic Forms, Elastic Slots, Safe Formulas, and Outbox."""

from __future__ import annotations

import os
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request, status
from jsonschema import Draft202012Validator
from pydantic import BaseModel, Field
from sqlalchemy import asc, desc, func, select, update
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from tian_auth_sdk.context import ActorType, TenantContext
from tian_auth_sdk.pool import pool_kwargs
from tian_auth_sdk.rls import attach_pg_rls_listener, system_bypass_scope
from tian_auth_sdk.service_auth import enforce_ctx_identity, install_service_auth
from tian_contracts.events import DomainEventEnvelope, EventSubjects
from tian_contracts.forms import FormIndexMapping, FormRecordSubmittedPayload
from tian_contracts.workflows import WorkflowFinishedPayload
from tian_kernel.messaging import EventBroker, NatsJetStreamBroker, build_event_broker
from tian_kernel.observability import FastORJSONResponse, attach_kernel_probes, configure_structured_logging
from tian_kernel.storage_router import DynamicEngineRegistry, StorageTopologyRouter

from form_service.formula import FormulaSecurityError, evaluate_safe_formula
from form_service.models import FormBase, FormDefinition, FormOutboxEvent, FormRecord

VALID_STR_SLOTS = {f"str_{i}" for i in range(1, 11)}
VALID_NUM_SLOTS = {f"num_{i}" for i in range(1, 6)}
VALID_DT_SLOTS = {f"dt_{i}" for i in range(1, 6)}


class FormDefCreate(BaseModel):
    tenant_id: str
    root_tenant_id: str | None = None
    form_key: str = Field(min_length=2, max_length=64)
    title: str = Field(min_length=1, max_length=200)
    category: str = Field(default="GENERAL", max_length=64)
    json_schema: dict[str, Any] = Field(default_factory=dict)
    ui_schema: dict[str, Any] = Field(default_factory=dict)
    index_mapping: FormIndexMapping = Field(default_factory=FormIndexMapping)
    formula_rules: dict[str, str] = Field(default_factory=dict)


class FormRecordCreate(BaseModel):
    tenant_id: str
    root_tenant_id: str | None = None
    form_key: str
    title: str = Field(min_length=1, max_length=255)
    reporter_id: str
    form_data: dict[str, Any] = Field(default_factory=dict)
    start_workflow: bool = False
    wf_key: str | None = None


class FormRecordUpdate(BaseModel):
    tenant_id: str
    root_tenant_id: str | None = None
    title: str | None = None
    form_data: dict[str, Any] | None = None
    row_version: int | None = None


def _parse_iso_dt(raw: Any) -> datetime | None:
    if raw is None or raw == "":
        return None
    if isinstance(raw, datetime):
        return raw if raw.tzinfo else raw.replace(tzinfo=UTC)
    try:
        dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=UTC)
    except ValueError:
        return None


def _extract_slots(mapping_raw: dict[str, Any], form_data: dict[str, Any]) -> dict[str, Any]:
    mapping = FormIndexMapping.model_validate(mapping_raw or {})
    slots: dict[str, Any] = {}
    for slot_col, field_key in mapping.str_slots.items():
        if slot_col in VALID_STR_SLOTS and field_key in form_data and form_data[field_key] is not None:
            slots[slot_col] = str(form_data[field_key])[:255]
    for slot_col, field_key in mapping.num_slots.items():
        if slot_col in VALID_NUM_SLOTS and field_key in form_data and form_data[field_key] is not None:
            try:
                slots[slot_col] = float(form_data[field_key])
            except (TypeError, ValueError):
                pass
    for slot_col, field_key in mapping.dt_slots.items():
        if slot_col in VALID_DT_SLOTS and field_key in form_data:
            parsed = _parse_iso_dt(form_data[field_key])
            if parsed is not None:
                slots[slot_col] = parsed
    return slots


def _make_ctx(tenant_id: str, root_tenant_id: str | None = None, user_id: str = "system") -> TenantContext:
    rtid = root_tenant_id or tenant_id
    return TenantContext(
        user_id=user_id,
        actor_tenant_id=tenant_id,
        effective_tenant_id=tenant_id,
        root_tenant_id=rtid,
        effective_tenant_path=f"/{rtid}/{tenant_id}/" if rtid != tenant_id else f"/{rtid}/",
        db_shard_key="default",
        perm_version=1,
        trace_id=str(uuid.uuid4()).replace("-", ""),
    )


def create_form_app(
    *,
    engine: AsyncEngine | None = None,
    database_url: str | None = None,
    router: StorageTopologyRouter | None = None,
    broker: EventBroker | None = None,
    auto_create_schema: bool = False,
) -> FastAPI:
    configure_structured_logging("form-service")
    owns_engine = engine is None and router is None
    if router is not None:
        storage_router = router
        default_engine = router._registry.get_or_create("default")
    else:
        url = database_url or os.getenv(
            "FORM_DATABASE_URL",
            "postgresql+asyncpg://ehs@pgbouncer:6432/tian_form_db",
        )
        default_engine = engine or create_async_engine(url, **pool_kwargs(url))
        reg = DynamicEngineRegistry(default_engine=default_engine)
        storage_router = StorageTopologyRouter(reg)

    attach_pg_rls_listener(default_engine)
    event_broker: EventBroker = broker or build_event_broker()

    async def _on_workflow_finished(envelope: DomainEventEnvelope) -> None:
        payload = WorkflowFinishedPayload.model_validate(envelope.payload)
        if payload.biz_type != "FORM_RECORD":
            return
        ctx = _make_ctx(payload.tenant_id, payload.root_tenant_id)
        async with storage_router.session(ctx) as (session, _target):
            await session.execute(
                update(FormRecord)
                .where(FormRecord.id == payload.biz_id, FormRecord.tenant_id == payload.tenant_id)
                .values(biz_status=payload.final_status, workflow_inst_id=payload.instance_id)
            )
            await session.commit()

    event_broker.subscribe(
        EventSubjects.WORKFLOW_INSTANCE_FINISHED,
        _on_workflow_finished,
        consumer_group="form-service-wf-callback",
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        if auto_create_schema:
            # 建表是无 ctx 的系统路径，显式 bypass
            with system_bypass_scope():
                async with default_engine.begin() as conn:
                    await conn.run_sync(FormBase.metadata.create_all)
        if isinstance(event_broker, NatsJetStreamBroker):
            await event_broker.connect()
        try:
            yield
        finally:
            if isinstance(event_broker, NatsJetStreamBroker):
                await event_broker.close()
            if owns_engine:
                await default_engine.dispose()

    app = FastAPI(
        title="Tian-Admin v2 Form Service",
        version="0.2.0",
        default_response_class=FastORJSONResponse,
        lifespan=lifespan,
    )
    install_service_auth(app)
    app.state.storage_router = storage_router
    app.state.broker = event_broker

    async def _db_ready() -> bool:
        # 就绪探针是无 ctx 的系统检查，显式 bypass
        with system_bypass_scope():
            async with default_engine.connect() as conn:
                await conn.execute(select(1))
        return True

    attach_kernel_probes(app, service_name="form-service", readiness_checks={"postgres": _db_ready})

    @app.post("/api/v1/forms/definitions", status_code=status.HTTP_201_CREATED)
    async def create_definition(request: Request, body: FormDefCreate) -> dict[str, Any]:
        # 身份只认签名 ctx：请求体声称的租户不一致即拒绝，并以 ctx 覆盖
        auth_ctx = enforce_ctx_identity(
            request, tenant_id=body.tenant_id, root_tenant_id=body.root_tenant_id
        )
        if auth_ctx is not None and auth_ctx.actor_type != ActorType.SYSTEM:
            body.tenant_id = auth_ctx.effective_tenant_id
            body.root_tenant_id = auth_ctx.root_tenant_id
        ctx = _make_ctx(body.tenant_id, body.root_tenant_id)
        async with storage_router.session(ctx) as (session, _target):
            max_ver = (
                await session.execute(
                    select(func.max(FormDefinition.version)).where(
                        FormDefinition.tenant_id == body.tenant_id,
                        FormDefinition.form_key == body.form_key,
                    )
                )
            ).scalar_one_or_none() or 0
            defn = FormDefinition(
                tenant_id=body.tenant_id,
                root_tenant_id=body.root_tenant_id or body.tenant_id,
                form_key=body.form_key,
                version=max_ver + 1,
                title=body.title,
                category=body.category,
                json_schema=body.json_schema,
                ui_schema=body.ui_schema,
                index_mapping=body.index_mapping.model_dump(mode="json"),
                formula_rules=body.formula_rules,
                status="PUBLISHED",
            )
            session.add(defn)
            await session.commit()
            await session.refresh(defn)
            return {
                "id": defn.id,
                "tenant_id": defn.tenant_id,
                "root_tenant_id": defn.root_tenant_id,
                "form_key": defn.form_key,
                "version": defn.version,
                "title": defn.title,
                "category": defn.category,
                "json_schema": defn.json_schema,
                "ui_schema": defn.ui_schema,
                "index_mapping": defn.index_mapping,
                "formula_rules": defn.formula_rules,
                "status": defn.status,
            }

    @app.get("/api/v1/forms/definitions")
    async def list_definitions(
        request: Request,
        tenant_id: str = Query(...),
        root_tenant_id: str | None = Query(default=None),
        form_key: str | None = Query(default=None),
    ) -> list[dict[str, Any]]:
        enforce_ctx_identity(request, tenant_id=tenant_id, root_tenant_id=root_tenant_id)
        ctx = _make_ctx(tenant_id, root_tenant_id)
        async with storage_router.session(ctx) as (session, _target):
            stmt = select(FormDefinition).where(FormDefinition.tenant_id == tenant_id)
            if form_key:
                stmt = stmt.where(FormDefinition.form_key == form_key)
            stmt = stmt.order_by(desc(FormDefinition.version))
            rows = (await session.execute(stmt)).scalars().all()
            return [
                {
                    "id": d.id,
                    "tenant_id": d.tenant_id,
                    "form_key": d.form_key,
                    "version": d.version,
                    "title": d.title,
                    "category": d.category,
                    "index_mapping": d.index_mapping,
                    "formula_rules": d.formula_rules,
                    "status": d.status,
                }
                for d in rows
            ]

    @app.post("/api/v1/forms/records", status_code=status.HTTP_201_CREATED)
    async def create_record(request: Request, body: FormRecordCreate) -> dict[str, Any]:
        # 填报人只认签名 ctx，禁止冒充他人填报或跨集团落单
        auth_ctx = enforce_ctx_identity(
            request,
            tenant_id=body.tenant_id,
            root_tenant_id=body.root_tenant_id,
            user_id=body.reporter_id,
        )
        if auth_ctx is not None and auth_ctx.actor_type != ActorType.SYSTEM:
            body.tenant_id = auth_ctx.effective_tenant_id
            body.root_tenant_id = auth_ctx.root_tenant_id
            body.reporter_id = auth_ctx.user_id
        ctx = _make_ctx(body.tenant_id, body.root_tenant_id, user_id=body.reporter_id)
        async with storage_router.session(ctx) as (session, target):
            defn = (
                await session.execute(
                    select(FormDefinition)
                    .where(
                        FormDefinition.tenant_id == body.tenant_id,
                        FormDefinition.form_key == body.form_key,
                        FormDefinition.status == "PUBLISHED",
                    )
                    .order_by(desc(FormDefinition.version))
                    .limit(1)
                )
            ).scalar_one_or_none()
            if defn is None:
                raise HTTPException(status_code=404, detail=f"Published form {body.form_key!r} not found.")

            data = dict(body.form_data)
            # 1. Safe formula evaluation
            for target_field, expr in (defn.formula_rules or {}).items():
                try:
                    data[target_field] = evaluate_safe_formula(expr, data)
                except FormulaSecurityError as exc:
                    raise HTTPException(
                        status_code=422, detail=f"Formula error on {target_field}: {exc}"
                    ) from exc

            # 2. JSON Schema validation
            if defn.json_schema:
                validator = Draft202012Validator(defn.json_schema)
                errors = [e.message for e in validator.iter_errors(data)]
                if errors:
                    raise HTTPException(status_code=422, detail={"schema_errors": errors})

            # 3. Extract elastic index slots
            slots = _extract_slots(defn.index_mapping, data)
            record_no = f"FRM-{datetime.now(UTC).strftime('%Y%m%d')}-{uuid.uuid4().hex[:8].upper()}"
            biz_status = "PENDING_APPROVAL" if body.start_workflow else "SUBMITTED"

            rec = FormRecord(
                tenant_id=body.tenant_id,
                root_tenant_id=body.root_tenant_id or body.tenant_id,
                form_def_id=defn.id,
                form_key=defn.form_key,
                form_version=defn.version,
                record_no=record_no,
                title=body.title,
                biz_status=biz_status,
                reporter_id=body.reporter_id,
                form_data=data,
                **slots,
            )
            session.add(rec)
            await session.flush()

            # 4. Transactional Outbox in the exact same DB transaction
            submitted_payload = FormRecordSubmittedPayload(
                record_id=rec.id,
                record_no=rec.record_no,
                tenant_id=rec.tenant_id,
                root_tenant_id=rec.root_tenant_id,
                form_key=rec.form_key,
                form_version=rec.form_version,
                title=rec.title,
                reporter_id=rec.reporter_id,
                start_workflow=body.start_workflow,
                wf_key=body.wf_key,
                form_data=data,
            )
            outbox = FormOutboxEvent(
                tenant_id=rec.tenant_id,
                root_tenant_id=rec.root_tenant_id,
                subject=EventSubjects.FORM_RECORD_SUBMITTED,
                payload_json=submitted_payload.model_dump(mode="json"),
                published=False,
            )
            session.add(outbox)
            await session.commit()

            # 5. Optional online DUAL_WRITE during tenant storage migration
            async with storage_router.dual_write_session(target) as dual_sess:
                if dual_sess is not None:
                    dual_sess.add(
                        FormRecord(
                            id=rec.id,
                            tenant_id=rec.tenant_id,
                            root_tenant_id=rec.root_tenant_id,
                            form_def_id=rec.form_def_id,
                            form_key=rec.form_key,
                            form_version=rec.form_version,
                            record_no=rec.record_no,
                            title=rec.title,
                            biz_status=rec.biz_status,
                            reporter_id=rec.reporter_id,
                            form_data=data,
                            **slots,
                        )
                    )
                    await dual_sess.commit()

            # 6. Immediate best-effort relay (background Outbox worker handles retries on failure)
            await event_broker.publish(
                DomainEventEnvelope(
                    event_id=outbox.id,
                    subject=outbox.subject,
                    root_tenant_id=outbox.root_tenant_id,
                    tenant_id=outbox.tenant_id,
                    actor_id=body.reporter_id,
                    source_service="form-service",
                    payload=outbox.payload_json,
                )
            )
            outbox.published = True
            outbox.published_at = datetime.now(UTC)
            await session.commit()

            return {
                "id": rec.id,
                "record_no": rec.record_no,
                "tenant_id": rec.tenant_id,
                "form_key": rec.form_key,
                "form_version": rec.form_version,
                "title": rec.title,
                "biz_status": rec.biz_status,
                "form_data": rec.form_data,
                "slots": slots,
                "row_version": rec.row_version,
                "shard_key": target.shard_key,
            }

    @app.get("/api/v1/forms/records")
    async def list_records_fast(
        request: Request,
        tenant_id: str = Query(...),
        root_tenant_id: str | None = Query(default=None),
        form_key: str | None = Query(default=None),
        biz_status: str | None = Query(default=None),
        str_1: str | None = Query(default=None),
        str_2: str | None = Query(default=None),
        num_1_gte: float | None = Query(default=None),
        num_1_lte: float | None = Query(default=None),
        sort_by: str = Query(default="created_at"),
        sort_dir: str = Query(default="desc"),
        limit: int = Query(default=50, ge=1, le=500),
        offset: int = Query(default=0, ge=0),
    ) -> dict[str, Any]:
        """High-throughput SQLAlchemy Core read path bypassing ORM entity hydration."""
        enforce_ctx_identity(request, tenant_id=tenant_id, root_tenant_id=root_tenant_id)
        ctx = _make_ctx(tenant_id, root_tenant_id)
        tbl = FormRecord.__table__
        allowed_sort_cols = {"created_at", "updated_at", "num_1", "num_2", "str_1", "dt_1"}
        order_col = tbl.c[sort_by] if sort_by in allowed_sort_cols else tbl.c.created_at
        order_expr = asc(order_col) if sort_dir.lower() == "asc" else desc(order_col)

        async with storage_router.session(ctx) as (session, target):
            conds = [tbl.c.tenant_id == tenant_id]
            if form_key:
                conds.append(tbl.c.form_key == form_key)
            if biz_status:
                conds.append(tbl.c.biz_status == biz_status)
            if str_1 is not None:
                conds.append(tbl.c.str_1 == str_1)
            if str_2 is not None:
                conds.append(tbl.c.str_2 == str_2)
            if num_1_gte is not None:
                conds.append(tbl.c.num_1 >= num_1_gte)
            if num_1_lte is not None:
                conds.append(tbl.c.num_1 <= num_1_lte)

            total = (await session.execute(select(func.count()).select_from(tbl).where(*conds))).scalar_one()
            rows = (
                (
                    await session.execute(
                        select(
                            tbl.c.id,
                            tbl.c.record_no,
                            tbl.c.tenant_id,
                            tbl.c.form_key,
                            tbl.c.form_version,
                            tbl.c.title,
                            tbl.c.biz_status,
                            tbl.c.workflow_inst_id,
                            tbl.c.reporter_id,
                            tbl.c.form_data,
                            tbl.c.str_1,
                            tbl.c.str_2,
                            tbl.c.num_1,
                            tbl.c.dt_1,
                            tbl.c.row_version,
                            tbl.c.created_at,
                        )
                        .where(*conds)
                        .order_by(order_expr)
                        .limit(limit)
                        .offset(offset)
                    )
                )
                .mappings()
                .all()
            )
            return {
                "total": total,
                "shard_key": target.shard_key,
                "items": [dict(r) for r in rows],
            }

    @app.get("/api/v1/forms/records/{record_id}")
    async def get_record(
        request: Request,
        record_id: str,
        tenant_id: str = Query(...),
        root_tenant_id: str | None = Query(default=None),
    ) -> dict[str, Any]:
        enforce_ctx_identity(request, tenant_id=tenant_id, root_tenant_id=root_tenant_id)
        ctx = _make_ctx(tenant_id, root_tenant_id)
        async with storage_router.session(ctx) as (session, _target):
            rec = (
                await session.execute(
                    select(FormRecord).where(FormRecord.id == record_id, FormRecord.tenant_id == tenant_id)
                )
            ).scalar_one_or_none()
            if rec is None:
                raise HTTPException(status_code=404, detail="Form record not found.")
            return {
                "id": rec.id,
                "record_no": rec.record_no,
                "tenant_id": rec.tenant_id,
                "form_key": rec.form_key,
                "title": rec.title,
                "biz_status": rec.biz_status,
                "workflow_inst_id": rec.workflow_inst_id,
                "form_data": rec.form_data,
                "row_version": rec.row_version,
            }

    return app
