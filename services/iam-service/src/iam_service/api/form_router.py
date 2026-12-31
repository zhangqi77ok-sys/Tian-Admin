"""动态表单管理接口：定义写端点须持有 sys:form:* 权限，单据端点身份只认签名 ctx 并锁定本集团。"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, Query, Response, status
from jsonschema import Draft202012Validator
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from tian_auth_sdk.context import TenantContext

from iam_service.api.deps import (
    IAMContainer,
    ensure_authenticated_or_dev,
    ensure_permission,
    ensure_same_root,
    ensure_tenant_same_root,
    get_container,
    get_optional_actor_ctx,
    get_session,
    is_platform_superadmin,
    require_permission,
    resolve_actor_id,
)
from iam_service.exceptions import ConflictError, IAMError, NotFoundError
from iam_service.models.form import FormDefinition, FormRecord
from iam_service.models.tenant import Tenant
from iam_service.models.workflow import WfDefinition

router = APIRouter(prefix="/api/v1/forms", tags=["forms"])


class FormDefCreate(BaseModel):
    tenant_id: str
    form_key: str = Field(min_length=2, max_length=64)
    title: str = Field(min_length=1, max_length=200)
    category: str = Field(default="GENERAL", max_length=64)
    json_schema: dict[str, Any] = Field(default_factory=dict)
    ui_schema: dict[str, Any] = Field(default_factory=dict)


class FormDefUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    category: str | None = Field(default=None, max_length=64)
    json_schema: dict[str, Any] | None = None
    ui_schema: dict[str, Any] | None = None


class FormDefOut(BaseModel):
    id: str
    tenant_id: str
    root_tenant_id: str
    form_key: str
    version: int
    title: str
    category: str
    category_label: str | None = None
    category_color: str | None = None
    json_schema: dict[str, Any]
    ui_schema: dict[str, Any]
    status: str
    created_at: datetime
    updated_at: datetime


class FormRecordCreate(BaseModel):
    tenant_id: str
    form_key: str
    title: str = Field(min_length=1, max_length=255)
    reporter_id: str
    form_data: dict[str, Any] = Field(default_factory=dict)
    start_workflow: bool = False


class FormRecordUpdate(BaseModel):
    title: str | None = None
    form_data: dict[str, Any] | None = None
    row_version: int | None = None


class FormRecordOut(BaseModel):
    id: str
    tenant_id: str
    root_tenant_id: str
    form_def_id: str
    form_key: str
    form_version: int
    record_no: str
    title: str
    biz_status: str
    workflow_inst_id: str | None
    reporter_id: str
    form_data: dict[str, Any]
    row_version: int
    created_at: datetime
    updated_at: datetime


def _def_to_out(
    d: FormDefinition,
    *,
    category_label: str | None = None,
    category_color: str | None = None,
) -> FormDefOut:
    return FormDefOut(
        id=d.id,
        tenant_id=d.tenant_id,
        root_tenant_id=d.root_tenant_id,
        form_key=d.form_key,
        version=d.version,
        title=d.title,
        category=d.category,
        category_label=category_label or d.category,
        category_color=category_color,
        json_schema=d.json_schema or {},
        ui_schema=d.ui_schema or {},
        status=d.status,
        created_at=d.created_at,
        updated_at=d.updated_at,
    )


def _rec_to_out(r: FormRecord) -> FormRecordOut:
    return FormRecordOut(
        id=r.id,
        tenant_id=r.tenant_id,
        root_tenant_id=r.root_tenant_id,
        form_def_id=r.form_def_id,
        form_key=r.form_key,
        form_version=r.form_version,
        record_no=r.record_no,
        title=r.title,
        biz_status=r.biz_status,
        workflow_inst_id=r.workflow_inst_id,
        reporter_id=r.reporter_id,
        form_data=r.form_data or {},
        row_version=r.row_version,
        created_at=r.created_at,
        updated_at=r.updated_at,
    )


def _validate_against_schema(schema: dict[str, Any], payload: dict[str, Any]) -> None:
    if not schema or schema.get("type") != "object":
        return
    validator = Draft202012Validator(schema)
    errors = sorted(validator.iter_errors(payload), key=lambda e: list(e.path))
    if errors:
        msg = "; ".join(
            f"{'.'.join(str(p) for p in e.path) or 'root'}: {e.message}" for e in errors[:5]
        )
        raise IAMError(f"表单数据校验失败：{msg}", code="FORM_VALIDATION_FAILED", status_code=400)


@router.get("/definitions", response_model=list[FormDefOut])
async def list_form_definitions(
    tenant_id: str | None = Query(default=None),
    form_key: str | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    ctx: TenantContext | None = Depends(get_optional_actor_ctx),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> list[FormDefOut]:
    # 表单定义含字段结构，须登录且只能读本集团定义
    ensure_authenticated_or_dev(ctx)
    if tenant_id:
        await ensure_tenant_same_root(
            container, session, ctx, tenant_id, detail="禁止跨集团查看表单定义"
        )
    stmt = select(FormDefinition).order_by(FormDefinition.form_key.asc(), FormDefinition.version.desc())
    if ctx is not None and not is_platform_superadmin(ctx):
        stmt = stmt.where(FormDefinition.root_tenant_id == ctx.root_tenant_id)
    if tenant_id:
        stmt = stmt.where(FormDefinition.tenant_id == tenant_id)
    if form_key:
        stmt = stmt.where(FormDefinition.form_key == form_key)
    if status_filter:
        stmt = stmt.where(FormDefinition.status == status_filter)
    rows = list((await session.execute(stmt)).scalars().all())
    dict_map = await container.dict_service.get_dict_map(session)
    out: list[FormDefOut] = []
    for d in rows:
        label, color = container.dict_service.translate_from_map(
            dict_map, "form_category", d.category
        )
        out.append(_def_to_out(d, category_label=label, category_color=color))
    return out


@router.post("/definitions", response_model=FormDefOut, status_code=status.HTTP_201_CREATED)
async def create_form_definition(
    payload: FormDefCreate,
    ctx: TenantContext | None = Depends(
        require_permission("sys:form:create", "sys:form:manage")
    ),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> FormDefOut:
    tenant = await session.get(Tenant, payload.tenant_id)
    if tenant is None:
        raise NotFoundError("租户不存在")
    ensure_same_root(ctx, tenant.root_tenant_id)

    max_ver = (
        await session.execute(
            select(func.coalesce(func.max(FormDefinition.version), 0)).where(
                FormDefinition.tenant_id == payload.tenant_id,
                FormDefinition.form_key == payload.form_key,
            )
        )
    ).scalar_one()

    form_def = FormDefinition(
        tenant_id=tenant.id,
        root_tenant_id=tenant.root_tenant_id,
        form_key=payload.form_key,
        version=int(max_ver) + 1,
        title=payload.title,
        category=payload.category,
        json_schema=payload.json_schema,
        ui_schema=payload.ui_schema,
        status="DRAFT",
    )
    session.add(form_def)
    await session.flush()
    await container.audit_service.append_log(
        session,
        tenant_id=tenant.id,
        root_tenant_id=tenant.root_tenant_id,
        actor_id=ctx.user_id if ctx is not None else "system",
        action="FORM_DEF_CREATE",
        resource_type="FORM_DEFINITION",
        resource_id=form_def.id,
        after_snapshot={"form_key": form_def.form_key, "version": form_def.version, "title": form_def.title},
    )
    dict_map = await container.dict_service.get_dict_map(session)
    cat_label, cat_color = container.dict_service.translate_from_map(
        dict_map, "form_category", form_def.category
    )
    return _def_to_out(form_def, category_label=cat_label, category_color=cat_color)


@router.put("/definitions/{def_id}", response_model=FormDefOut)
async def update_form_definition(
    def_id: str,
    payload: FormDefUpdate,
    ctx: TenantContext | None = Depends(
        require_permission("sys:form:create", "sys:form:update", "sys:form:manage")
    ),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> FormDefOut:
    form_def = await session.get(FormDefinition, def_id)
    if form_def is None:
        raise NotFoundError("表单定义不存在")
    ensure_same_root(ctx, form_def.root_tenant_id)
    if payload.title is not None:
        form_def.title = payload.title
    if payload.category is not None:
        form_def.category = payload.category
    if payload.json_schema is not None:
        form_def.json_schema = payload.json_schema
    if payload.ui_schema is not None:
        form_def.ui_schema = payload.ui_schema
    await session.flush()
    await session.refresh(form_def)
    await container.audit_service.append_log(
        session,
        tenant_id=form_def.tenant_id,
        root_tenant_id=form_def.root_tenant_id,
        actor_id=ctx.user_id if ctx is not None else "system",
        action="FORM_DEF_UPDATE",
        resource_type="FORM_DEFINITION",
        resource_id=form_def.id,
        after_snapshot={"form_key": form_def.form_key, "version": form_def.version},
    )
    dict_map = await container.dict_service.get_dict_map(session)
    cat_label, cat_color = container.dict_service.translate_from_map(
        dict_map, "form_category", form_def.category
    )
    return _def_to_out(form_def, category_label=cat_label, category_color=cat_color)


@router.post("/definitions/{def_id}/publish", response_model=FormDefOut)
async def publish_form_definition(
    def_id: str,
    ctx: TenantContext | None = Depends(
        require_permission("sys:form:publish", "sys:form:manage")
    ),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> FormDefOut:
    form_def = await session.get(FormDefinition, def_id)
    if form_def is None:
        raise NotFoundError("表单定义不存在")
    ensure_same_root(ctx, form_def.root_tenant_id)
    # 同一 (tenant_id, form_key) 的旧已发布版本降级为已废弃
    others = list(
        (
            await session.execute(
                select(FormDefinition).where(
                    FormDefinition.tenant_id == form_def.tenant_id,
                    FormDefinition.form_key == form_def.form_key,
                    FormDefinition.status == "PUBLISHED",
                    FormDefinition.id != form_def.id,
                )
            )
        )
        .scalars()
        .all()
    )
    for o in others:
        o.status = "DEPRECATED"
    form_def.status = "PUBLISHED"
    await session.flush()
    await session.refresh(form_def)
    await container.audit_service.append_log(
        session,
        tenant_id=form_def.tenant_id,
        root_tenant_id=form_def.root_tenant_id,
        actor_id=ctx.user_id if ctx is not None else "system",
        action="FORM_DEF_PUBLISH",
        resource_type="FORM_DEFINITION",
        resource_id=form_def.id,
        after_snapshot={"form_key": form_def.form_key, "version": form_def.version},
    )
    dict_map = await container.dict_service.get_dict_map(session)
    cat_label, cat_color = container.dict_service.translate_from_map(
        dict_map, "form_category", form_def.category
    )
    return _def_to_out(form_def, category_label=cat_label, category_color=cat_color)


@router.delete("/definitions/{def_id}")
async def delete_form_definition(
    def_id: str,
    ctx: TenantContext | None = Depends(
        require_permission("sys:form:delete", "sys:form:publish", "sys:form:manage")
    ),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    form_def = await session.get(FormDefinition, def_id)
    if form_def is None:
        raise NotFoundError("表单定义不存在")
    ensure_same_root(ctx, form_def.root_tenant_id)
    rec_cnt = (
        await session.execute(
            select(func.count()).select_from(FormRecord).where(FormRecord.form_def_id == def_id)
        )
    ).scalar_one()
    if int(rec_cnt) > 0:
        raise ConflictError("该表单版本已有业务单据数据，禁止删除", code="FORM_DEF_IN_USE")
    await session.delete(form_def)
    await session.flush()
    return {"deleted": True, "id": def_id}


@router.get("/records", response_model=list[FormRecordOut])
async def list_form_records(
    response: Response,
    tenant_id: str | None = Query(default=None),
    form_key: str | None = Query(default=None),
    biz_status: str | None = Query(default=None),
    # 单据随业务量无限增长，默认有界分页（与审计/文件列表口径一致）
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    ctx: TenantContext | None = Depends(get_optional_actor_ctx),
    session: AsyncSession = Depends(get_session),
) -> list[FormRecordOut]:
    ensure_authenticated_or_dev(ctx)
    stmt = select(FormRecord).order_by(FormRecord.created_at.desc())
    if ctx is not None and not is_platform_superadmin(ctx):
        # 非平台用户只看本集团单据，tenant_id 参数也不能越界探测
        stmt = stmt.where(FormRecord.root_tenant_id == ctx.root_tenant_id)
        if tenant_id:
            tenant = await session.get(Tenant, tenant_id)
            if tenant is not None:
                ensure_same_root(ctx, tenant.root_tenant_id)
    if tenant_id:
        stmt = stmt.where(FormRecord.tenant_id == tenant_id)
    if form_key:
        stmt = stmt.where(FormRecord.form_key == form_key)
    if biz_status:
        stmt = stmt.where(FormRecord.biz_status == biz_status)
    # 总数走响应头：AI 问数/前端分页无需拉全量再数
    total = (
        await session.execute(select(func.count()).select_from(stmt.subquery()))
    ).scalar_one()
    response.headers["X-Total-Count"] = str(int(total))
    stmt = stmt.limit(limit).offset(offset)
    rows = list((await session.execute(stmt)).scalars().all())
    return [_rec_to_out(r) for r in rows]


@router.post("/records", response_model=FormRecordOut, status_code=status.HTTP_201_CREATED)
async def create_form_record(
    payload: FormRecordCreate,
    ctx: TenantContext | None = Depends(get_optional_actor_ctx),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> FormRecordOut:
    ensure_authenticated_or_dev(ctx)
    # 查找该集团最新已发布表单定义（集团内共享）
    tenant = await session.get(Tenant, payload.tenant_id)
    if tenant is None:
        raise NotFoundError("租户不存在")
    ensure_same_root(ctx, tenant.root_tenant_id)
    # 填报人只认签名 ctx，请求体 reporter_id 不可冒充他人
    reporter_id = resolve_actor_id(ctx, payload.reporter_id)

    stmt = (
        select(FormDefinition)
        .where(
            FormDefinition.form_key == payload.form_key,
            FormDefinition.status == "PUBLISHED",
            FormDefinition.root_tenant_id == tenant.root_tenant_id,
        )
        .order_by(FormDefinition.version.desc())
    )
    form_def = (await session.execute(stmt)).scalars().first()
    if form_def is None:
        raise NotFoundError(f"未找到已发布的表单定义: {payload.form_key}")

    _validate_against_schema(form_def.json_schema or {}, payload.form_data)

    cnt = (await session.execute(select(func.count()).select_from(FormRecord))).scalar_one()
    record_no = f"FM-{payload.form_key.upper()[:6]}-{int(cnt) + 1:05d}"

    rec = FormRecord(
        tenant_id=tenant.id,
        root_tenant_id=tenant.root_tenant_id,
        form_def_id=form_def.id,
        form_key=form_def.form_key,
        form_version=form_def.version,
        record_no=record_no,
        title=payload.title,
        biz_status="DRAFT",
        reporter_id=reporter_id,
        form_data=payload.form_data,
    )
    session.add(rec)
    await session.flush()
    await container.audit_service.append_log(
        session,
        tenant_id=tenant.id,
        root_tenant_id=tenant.root_tenant_id,
        actor_id=reporter_id,
        action="FORM_RECORD_CREATE",
        resource_type="FORM_RECORD",
        resource_id=rec.id,
        after_snapshot={"record_no": record_no, "form_key": rec.form_key, "version": rec.form_version},
    )
    if payload.start_workflow:
        wf_def = (
            await session.execute(
                select(WfDefinition)
                .where(
                    WfDefinition.form_key == form_def.form_key,
                    WfDefinition.is_published.is_(True),
                    WfDefinition.root_tenant_id == tenant.root_tenant_id,
                )
                .order_by(WfDefinition.version.desc())
            )
        ).scalars().first()
        if wf_def is None:
            raise NotFoundError(f"未找到与表单绑定的已发布流程: {form_def.form_key}")
        from iam_service.api.workflow_router import WfStartRequest, start_workflow_instance

        await start_workflow_instance(
            WfStartRequest(
                tenant_id=tenant.id,
                wf_key=wf_def.wf_key,
                biz_type="FORM_RECORD",
                biz_id=rec.id,
                title=payload.title,
                initiator_id=reporter_id,
                variables=payload.form_data,
            ),
            ctx=ctx,
            session=session,
            container=container,
        )
        await session.refresh(rec)
    return _rec_to_out(rec)


@router.get("/records/{record_id}", response_model=FormRecordOut)
async def get_form_record(
    record_id: str,
    ctx: TenantContext | None = Depends(get_optional_actor_ctx),
    session: AsyncSession = Depends(get_session),
) -> FormRecordOut:
    ensure_authenticated_or_dev(ctx)
    rec = await session.get(FormRecord, record_id)
    if rec is None:
        raise NotFoundError("单据不存在")
    ensure_same_root(ctx, rec.root_tenant_id)
    return _rec_to_out(rec)


@router.put("/records/{record_id}", response_model=FormRecordOut)
async def update_form_record(
    record_id: str,
    payload: FormRecordUpdate,
    ctx: TenantContext | None = Depends(get_optional_actor_ctx),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> FormRecordOut:
    ensure_authenticated_or_dev(ctx)
    rec = await session.get(FormRecord, record_id)
    if rec is None:
        raise NotFoundError("单据不存在")
    ensure_same_root(ctx, rec.root_tenant_id)
    if ctx is not None and not is_platform_superadmin(ctx) and rec.reporter_id != ctx.user_id:
        # 非填报人改单据须持有表单管理权限，普通同集团用户不可篡改他人单据
        await ensure_permission(container, session, ctx, "sys:form:manage")
    if payload.row_version is not None and rec.row_version != payload.row_version:
        raise ConflictError("单据已被他人修改，请刷新后重试", code="OPTIMISTIC_LOCK_CONFLICT")
    if payload.form_data is not None:
        form_def = await session.get(FormDefinition, rec.form_def_id)
        if form_def is not None:
            _validate_against_schema(form_def.json_schema or {}, payload.form_data)
        rec.form_data = payload.form_data
    if payload.title is not None:
        rec.title = payload.title
    rec.row_version += 1
    await session.flush()
    # flush 后服务端 onupdate 的 updated_at 已过期，须 refresh 才能同步读取
    await session.refresh(rec)
    return _rec_to_out(rec)
