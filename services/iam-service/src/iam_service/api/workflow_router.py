"""流程引擎管理接口：定义写端点须持有 sys:wf:* 权限并锁定本集团，实例/任务端点另行治理。"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from tian_auth_sdk.context import TenantContext

from iam_service.api.deps import (
    IAMContainer,
    ensure_same_root,
    get_container,
    get_session,
    require_permission,
)
from iam_service.exceptions import ConflictError, IAMError, NotFoundError
from iam_service.models.base import new_id
from iam_service.models.form import FormRecord
from iam_service.models.org import Department
from iam_service.models.rbac import Role, UserRole
from iam_service.models.system import Position, UserPosition
from iam_service.models.tenant import Tenant
from iam_service.models.user import User
from iam_service.models.workflow import WfDefinition, WfInstance, WfTask

router = APIRouter(prefix="/api/v1/workflows", tags=["workflows"])


def _normalize_graph_dsl(raw_dsl: dict[str, Any] | None) -> dict[str, Any]:
    """Guarantee every persisted workflow node has valid id, type, data, and {x, y} position."""
    dsl = raw_dsl if isinstance(raw_dsl, dict) else {}
    raw_nodes = dsl.get("nodes") if isinstance(dsl.get("nodes"), list) else []
    raw_edges = dsl.get("edges") if isinstance(dsl.get("edges"), list) else []

    norm_nodes: list[dict[str, Any]] = []
    for idx, item in enumerate(raw_nodes):
        if not isinstance(item, dict):
            continue
        node = dict(item)
        node["id"] = str(node.get("id") or f"node_{idx}")
        data = node.get("data") if isinstance(node.get("data"), dict) else {}
        node["data"] = data
        node["type"] = str(data.get("nodeType") or node.get("type") or "approval")
        pos = node.get("position")
        if (
            not isinstance(pos, dict)
            or not isinstance(pos.get("x"), (int, float))
            or not isinstance(pos.get("y"), (int, float))
        ):
            node["position"] = {"x": 60 + idx * 240, "y": 140}
        norm_nodes.append(node)

    norm_edges: list[dict[str, Any]] = []
    for idx, item in enumerate(raw_edges):
        if not isinstance(item, dict):
            continue
        src = item.get("source")
        tgt = item.get("target")
        if not src or not tgt:
            continue
        edge = dict(item)
        edge["id"] = str(edge.get("id") or f"edge_{idx}_{src}_{tgt}")
        edge["source"] = str(src)
        edge["target"] = str(tgt)
        norm_edges.append(edge)

    return {"nodes": norm_nodes, "edges": norm_edges}


class WfDefCreate(BaseModel):
    tenant_id: str
    wf_key: str = Field(min_length=2, max_length=64)
    name: str = Field(min_length=1, max_length=200)
    description: str | None = None
    form_key: str | None = None
    graph_dsl: dict[str, Any] = Field(default_factory=lambda: {"nodes": [], "edges": []})


class WfDefUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    form_key: str | None = None
    graph_dsl: dict[str, Any] | None = None


class WfDefOut(BaseModel):
    id: str
    tenant_id: str
    root_tenant_id: str
    wf_key: str
    version: int
    name: str
    description: str | None
    form_key: str | None
    graph_dsl: dict[str, Any]
    is_published: bool
    created_at: datetime
    updated_at: datetime


class WfStartRequest(BaseModel):
    tenant_id: str
    wf_key: str
    biz_type: str = "FORM_RECORD"
    biz_id: str
    title: str
    initiator_id: str
    variables: dict[str, Any] = Field(default_factory=dict)


class WfTaskActionRequest(BaseModel):
    actor_id: str
    action: str = Field(description="APPROVE | REJECT | DELEGATE")
    comment: str | None = None
    delegate_to_user_id: str | None = None


class WfWithdrawRequest(BaseModel):
    actor_id: str
    comment: str | None = None


class WfTaskOut(BaseModel):
    id: str
    instance_id: str
    node_id: str
    node_name: str
    assignee_id: str
    assignee_name: str | None = None
    approval_mode: str
    status: str
    action_comment: str | None
    created_at: datetime
    completed_at: datetime | None
    instance_title: str | None = None
    wf_key: str | None = None
    wf_version: int | None = None
    biz_type: str | None = None
    biz_id: str | None = None


class WfInstanceOut(BaseModel):
    id: str
    tenant_id: str
    wf_def_id: str
    wf_key: str
    wf_version: int
    biz_type: str
    biz_id: str
    title: str
    initiator_id: str
    status: str
    current_node_ids: list[str]
    variables: dict[str, Any]
    frozen_graph_dsl: dict[str, Any]
    started_at: datetime
    finished_at: datetime | None
    tasks: list[WfTaskOut] = Field(default_factory=list)


def _def_out(d: WfDefinition) -> WfDefOut:
    return WfDefOut(
        id=d.id,
        tenant_id=d.tenant_id,
        root_tenant_id=d.root_tenant_id,
        wf_key=d.wf_key,
        version=d.version,
        name=d.name,
        description=d.description,
        form_key=d.form_key,
        graph_dsl=d.graph_dsl or {"nodes": [], "edges": []},
        is_published=d.is_published,
        created_at=d.created_at,
        updated_at=d.updated_at,
    )


async def _user_name_map(session: AsyncSession, user_ids: set[str]) -> dict[str, str]:
    if not user_ids:
        return {}
    rows = list((await session.execute(select(User).where(User.id.in_(user_ids)))).scalars().all())
    return {u.id: u.display_name for u in rows}


async def _resolve_assignees(
    session: AsyncSession,
    node_data: dict[str, Any],
    *,
    tenant_id: str,
    root_tenant_id: str,
    initiator_id: str,
    variables: dict[str, Any] | None = None,
) -> list[str]:
    assignee_type = str(node_data.get("assigneeType") or "USER").upper()
    assignee_ids = node_data.get("assigneeIds") or []
    role_code = node_data.get("roleCode")
    position_code = node_data.get("positionCode")
    dept_id = node_data.get("deptId")
    field_key = str(node_data.get("assigneeFieldKey") or "").strip()

    if assignee_type == "INITIATOR":
        return [initiator_id]
    if assignee_type == "USER" and assignee_ids:
        return [str(x) for x in assignee_ids]
    if assignee_type == "FORM_FIELD" and field_key and variables:
        raw_val = variables.get(field_key)
        if raw_val:
            cand_vals = raw_val if isinstance(raw_val, list) else [raw_val]
            resolved: list[str] = []
            for item in cand_vals:
                sval = str(item).strip()
                if not sval:
                    continue
                user = (
                    await session.execute(
                        select(User).where(
                            (User.id == sval) | (User.username == sval),
                            User.status == "ACTIVE",
                        )
                    )
                ).scalars().first()
                resolved.append(user.id if user is not None else sval)
            if resolved:
                return resolved
    if assignee_type == "ROLE" and role_code:
        role = (
            await session.execute(
                select(Role).where(
                    Role.code == str(role_code),
                    Role.tenant_id.in_([tenant_id, root_tenant_id]),
                )
            )
        ).scalars().first()
        if role is not None:
            uids = list(
                (await session.execute(select(UserRole.user_id).where(UserRole.role_id == role.id)))
                .scalars()
                .all()
            )
            if uids:
                return uids
    if assignee_type == "POSITION" and (position_code or assignee_ids):
        pos_stmt = select(Position).where(Position.tenant_id.in_([tenant_id, root_tenant_id]))
        if assignee_ids:
            pos_stmt = pos_stmt.where(Position.id == str(assignee_ids[0]))
        else:
            pos_stmt = pos_stmt.where(Position.code == str(position_code))
        pos = (await session.execute(pos_stmt)).scalars().first()
        if pos is not None:
            uids = list(
                (
                    await session.execute(
                        select(UserPosition.user_id).where(UserPosition.position_id == pos.id)
                    )
                )
                .scalars()
                .all()
            )
            if uids:
                return uids
    if assignee_type == "DEPARTMENT" and (dept_id or assignee_ids):
        target_dept = str(dept_id or assignee_ids[0])
        uids = list(
            (
                await session.execute(
                    select(User.id).where(User.dept_id == target_dept, User.status == "ACTIVE")
                )
            )
            .scalars()
            .all()
        )
        if uids:
            return uids
    if assignee_type == "MANAGER":
        initiator = await session.get(User, initiator_id)
        if initiator is not None and initiator.dept_id:
            dept = await session.get(Department, initiator.dept_id)
            search_dept_ids = [initiator.dept_id]
            if dept is not None and dept.parent_id:
                search_dept_ids.append(dept.parent_id)
            mgr = (
                await session.execute(
                    select(User.id).where(
                        User.dept_id.in_(search_dept_ids),
                        User.id != initiator_id,
                        User.status == "ACTIVE",
                    )
                )
            ).scalars().first()
            if mgr:
                return [mgr]
    # Fallback: first active user in root tenant so workflow never deadlocks in demo
    fallback = (
        await session.execute(
            select(User.id).where(User.root_tenant_id == root_tenant_id, User.status == "ACTIVE")
        )
    ).scalars().first()
    return [fallback] if fallback else [initiator_id]


def _next_nodes(graph: dict[str, Any], current_node_id: str, variables: dict[str, Any]) -> list[dict]:
    nodes_by_id = {n["id"]: n for n in graph.get("nodes", []) if "id" in n}
    outgoing = [e for e in graph.get("edges", []) if e.get("source") == current_node_id]
    if not outgoing:
        return []

    matched: list[dict] = []
    default_targets: list[dict] = []
    for edge in outgoing:
        data = edge.get("data") or {}
        cond = str(data.get("condition") or edge.get("label") or "").strip()
        target = nodes_by_id.get(edge.get("target", ""))
        if not target:
            continue
        if not cond or cond.lower() in ("default", "默认"):
            default_targets.append(target)
            continue
        # Safe simple comparison parser: `field >= 3`, `field == foo`, `field > 1000`
        if _eval_simple_condition(cond, variables):
            matched.append(target)
    return matched if matched else default_targets


def _eval_simple_condition(expr: str, variables: dict[str, Any]) -> bool:
    for op in (">=", "<=", "==", "!=", ">", "<"):
        if op in expr:
            left, right = [s.strip() for s in expr.split(op, 1)]
            val = variables.get(left)
            if val is None:
                return False
            try:
                lv = float(val)
                rv = float(right)
            except (TypeError, ValueError):
                lv = str(val)
                rv = right.strip("\"'")
            if op == ">=":
                return lv >= rv
            if op == "<=":
                return lv <= rv
            if op == "==":
                return lv == rv
            if op == "!=":
                return lv != rv
            if op == ">":
                return lv > rv
            if op == "<":
                return lv < rv
    return False


async def _spawn_for_nodes(
    session: AsyncSession,
    inst: WfInstance,
    target_nodes: list[dict],
) -> tuple[bool, list[str]]:
    """Advance graph from target_nodes. Returns (finished, active_node_ids)."""
    queue = list(target_nodes)
    active_ids: list[str] = []
    visited: set[str] = set()

    while queue:
        node = queue.pop(0)
        nid = node["id"]
        if nid in visited:
            continue
        visited.add(nid)
        ntype = str(node.get("type") or (node.get("data") or {}).get("nodeType") or "approval").lower()
        data = node.get("data") or {}
        if ntype in ("end",):
            continue
        if ntype in ("start", "condition", "gateway"):
            queue.extend(_next_nodes(inst.frozen_graph_dsl, nid, inst.variables or {}))
            continue
        assignees = await _resolve_assignees(
            session,
            data,
            tenant_id=inst.tenant_id,
            root_tenant_id=inst.root_tenant_id,
            initiator_id=inst.initiator_id,
            variables=inst.variables or {},
        )
        token = new_id()
        approval_mode = str(data.get("approvalMode") or "OR_SIGN").upper()
        label = str(data.get("label") or nid)
        for uid in assignees:
            session.add(
                WfTask(
                    tenant_id=inst.tenant_id,
                    root_tenant_id=inst.root_tenant_id,
                    instance_id=inst.id,
                    node_id=nid,
                    node_name=label,
                    execution_token_id=token,
                    assignee_id=uid,
                    approval_mode=approval_mode,
                    status="PENDING",
                )
            )
        active_ids.append(nid)

    return (len(active_ids) == 0), active_ids


async def _sync_form_record_status(
    session: AsyncSession, inst: WfInstance, biz_status: str
) -> None:
    if inst.biz_type != "FORM_RECORD":
        return
    rec = await session.get(FormRecord, inst.biz_id)
    if rec is not None:
        rec.biz_status = biz_status
        rec.workflow_inst_id = inst.id


@router.get("/definitions", response_model=list[WfDefOut])
async def list_wf_definitions(
    tenant_id: str | None = Query(default=None),
    wf_key: str | None = Query(default=None),
    session: AsyncSession = Depends(get_session),
) -> list[WfDefOut]:
    stmt = select(WfDefinition).order_by(WfDefinition.wf_key.asc(), WfDefinition.version.desc())
    if tenant_id:
        stmt = stmt.where(WfDefinition.tenant_id == tenant_id)
    if wf_key:
        stmt = stmt.where(WfDefinition.wf_key == wf_key)
    rows = list((await session.execute(stmt)).scalars().all())
    return [_def_out(d) for d in rows]


@router.post("/definitions", response_model=WfDefOut, status_code=status.HTTP_201_CREATED)
async def create_wf_definition(
    payload: WfDefCreate,
    ctx: TenantContext | None = Depends(
        require_permission("sys:wf:create", "sys:wf:manage")
    ),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> WfDefOut:
    tenant = await session.get(Tenant, payload.tenant_id)
    if tenant is None:
        raise NotFoundError("租户不存在")
    ensure_same_root(ctx, tenant.root_tenant_id)
    max_ver = (
        await session.execute(
            select(func.coalesce(func.max(WfDefinition.version), 0)).where(
                WfDefinition.tenant_id == tenant.id,
                WfDefinition.wf_key == payload.wf_key,
            )
        )
    ).scalar_one()
    wf_def = WfDefinition(
        tenant_id=tenant.id,
        root_tenant_id=tenant.root_tenant_id,
        wf_key=payload.wf_key,
        version=int(max_ver) + 1,
        name=payload.name,
        description=payload.description,
        form_key=payload.form_key,
        graph_dsl=_normalize_graph_dsl(payload.graph_dsl),
        is_published=False,
    )
    session.add(wf_def)
    await session.flush()
    await container.audit_service.append_log(
        session,
        tenant_id=tenant.id,
        root_tenant_id=tenant.root_tenant_id,
        actor_id=ctx.user_id if ctx is not None else "system",
        action="WF_DEF_CREATE",
        resource_type="WF_DEFINITION",
        resource_id=wf_def.id,
        after_snapshot={"wf_key": wf_def.wf_key, "version": wf_def.version, "name": wf_def.name},
    )
    return _def_out(wf_def)


@router.put("/definitions/{def_id}", response_model=WfDefOut)
async def update_wf_definition(
    def_id: str,
    payload: WfDefUpdate,
    ctx: TenantContext | None = Depends(
        require_permission("sys:wf:create", "sys:wf:update", "sys:wf:manage")
    ),
    session: AsyncSession = Depends(get_session),
) -> WfDefOut:
    wf_def = await session.get(WfDefinition, def_id)
    if wf_def is None:
        raise NotFoundError("流程定义不存在")
    ensure_same_root(ctx, wf_def.root_tenant_id)
    if payload.name is not None:
        wf_def.name = payload.name
    if payload.description is not None:
        wf_def.description = payload.description
    if payload.form_key is not None:
        wf_def.form_key = payload.form_key
    if payload.graph_dsl is not None:
        wf_def.graph_dsl = _normalize_graph_dsl(payload.graph_dsl)
    await session.flush()
    await session.refresh(wf_def)
    return _def_out(wf_def)


@router.post("/definitions/{def_id}/publish", response_model=WfDefOut)
async def publish_wf_definition(
    def_id: str,
    ctx: TenantContext | None = Depends(
        require_permission("sys:wf:publish", "sys:wf:manage")
    ),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> WfDefOut:
    wf_def = await session.get(WfDefinition, def_id)
    if wf_def is None:
        raise NotFoundError("流程定义不存在")
    ensure_same_root(ctx, wf_def.root_tenant_id)
    others = list(
        (
            await session.execute(
                select(WfDefinition).where(
                    WfDefinition.tenant_id == wf_def.tenant_id,
                    WfDefinition.wf_key == wf_def.wf_key,
                    WfDefinition.is_published.is_(True),
                    WfDefinition.id != wf_def.id,
                )
            )
        )
        .scalars()
        .all()
    )
    for o in others:
        o.is_published = False
    wf_def.is_published = True
    await session.flush()
    await session.refresh(wf_def)
    await container.audit_service.append_log(
        session,
        tenant_id=wf_def.tenant_id,
        root_tenant_id=wf_def.root_tenant_id,
        actor_id=ctx.user_id if ctx is not None else "system",
        action="WF_DEF_PUBLISH",
        resource_type="WF_DEFINITION",
        resource_id=wf_def.id,
        after_snapshot={"wf_key": wf_def.wf_key, "version": wf_def.version},
    )
    return _def_out(wf_def)


@router.delete("/definitions/{def_id}")
async def delete_wf_definition(
    def_id: str,
    ctx: TenantContext | None = Depends(
        require_permission("sys:wf:delete", "sys:wf:publish", "sys:wf:manage")
    ),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    wf_def = await session.get(WfDefinition, def_id)
    if wf_def is None:
        raise NotFoundError("流程定义不存在")
    ensure_same_root(ctx, wf_def.root_tenant_id)
    cnt = (
        await session.execute(
            select(func.count()).select_from(WfInstance).where(WfInstance.wf_def_id == def_id)
        )
    ).scalar_one()
    if int(cnt) > 0:
        raise ConflictError("该流程版本已有在途/历史实例，禁止删除", code="WF_DEF_IN_USE")
    await session.delete(wf_def)
    await session.flush()
    return {"deleted": True, "id": def_id}


@router.post("/instances/start", response_model=WfInstanceOut, status_code=status.HTTP_201_CREATED)
async def start_workflow_instance(
    payload: WfStartRequest,
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> WfInstanceOut:
    tenant = await session.get(Tenant, payload.tenant_id)
    if tenant is None:
        raise NotFoundError("租户不存在")
    wf_def = (
        await session.execute(
            select(WfDefinition)
            .where(
                WfDefinition.wf_key == payload.wf_key,
                WfDefinition.is_published.is_(True),
                WfDefinition.root_tenant_id == tenant.root_tenant_id,
            )
            .order_by(WfDefinition.version.desc())
        )
    ).scalars().first()
    if wf_def is None:
        raise NotFoundError(f"未找到已发布的流程定义: {payload.wf_key}")

    graph = wf_def.graph_dsl or {"nodes": [], "edges": []}
    start_node = next(
        (
            n
            for n in graph.get("nodes", [])
            if str(n.get("type") or (n.get("data") or {}).get("nodeType") or "").lower() == "start"
        ),
        None,
    )
    if start_node is None:
        raise IAMError("流程定义缺少开始节点", code="WF_MISSING_START_NODE", status_code=400)

    inst = WfInstance(
        tenant_id=tenant.id,
        root_tenant_id=tenant.root_tenant_id,
        wf_def_id=wf_def.id,
        wf_key=wf_def.wf_key,
        wf_version=wf_def.version,
        frozen_graph_dsl=graph,
        biz_type=payload.biz_type,
        biz_id=payload.biz_id,
        title=payload.title,
        initiator_id=payload.initiator_id,
        status="RUNNING",
        current_node_ids=[],
        variables=payload.variables,
    )
    session.add(inst)
    await session.flush()

    next_targets = _next_nodes(graph, start_node["id"], payload.variables)
    finished, active_ids = await _spawn_for_nodes(session, inst, next_targets)
    inst.current_node_ids = active_ids
    if finished:
        inst.status = "APPROVED"
        inst.finished_at = datetime.now(UTC)
        await _sync_form_record_status(session, inst, "APPROVED")
    else:
        await _sync_form_record_status(session, inst, "IN_APPROVAL")

    await session.flush()
    await container.audit_service.append_log(
        session,
        tenant_id=tenant.id,
        root_tenant_id=tenant.root_tenant_id,
        actor_id=payload.initiator_id,
        action="WF_INSTANCE_START",
        resource_type="WF_INSTANCE",
        resource_id=inst.id,
        after_snapshot={"wf_key": inst.wf_key, "version": inst.wf_version, "title": inst.title},
    )
    return await _build_instance_out(session, inst)


async def _build_instance_out(session: AsyncSession, inst: WfInstance) -> WfInstanceOut:
    tasks = list(
        (
            await session.execute(
                select(WfTask).where(WfTask.instance_id == inst.id).order_by(WfTask.created_at.asc())
            )
        )
        .scalars()
        .all()
    )
    names = await _user_name_map(session, {t.assignee_id for t in tasks})
    return WfInstanceOut(
        id=inst.id,
        tenant_id=inst.tenant_id,
        wf_def_id=inst.wf_def_id,
        wf_key=inst.wf_key,
        wf_version=inst.wf_version,
        biz_type=inst.biz_type,
        biz_id=inst.biz_id,
        title=inst.title,
        initiator_id=inst.initiator_id,
        status=inst.status,
        current_node_ids=list(inst.current_node_ids or []),
        variables=dict(inst.variables or {}),
        frozen_graph_dsl=dict(inst.frozen_graph_dsl or {}),
        started_at=inst.started_at,
        finished_at=inst.finished_at,
        tasks=[
            WfTaskOut(
                id=t.id,
                instance_id=t.instance_id,
                node_id=t.node_id,
                node_name=t.node_name,
                assignee_id=t.assignee_id,
                assignee_name=names.get(t.assignee_id),
                approval_mode=t.approval_mode,
                status=t.status,
                action_comment=t.action_comment,
                created_at=t.created_at,
                completed_at=t.completed_at,
            )
            for t in tasks
        ],
    )


@router.get("/instances", response_model=list[WfInstanceOut])
async def list_wf_instances(
    tenant_id: str | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    session: AsyncSession = Depends(get_session),
) -> list[WfInstanceOut]:
    stmt = select(WfInstance).order_by(WfInstance.started_at.desc())
    if tenant_id:
        stmt = stmt.where(WfInstance.tenant_id == tenant_id)
    if status_filter:
        stmt = stmt.where(WfInstance.status == status_filter)
    rows = list((await session.execute(stmt)).scalars().all())
    return [await _build_instance_out(session, i) for i in rows]


@router.get("/instances/{instance_id}", response_model=WfInstanceOut)
async def get_wf_instance(
    instance_id: str, session: AsyncSession = Depends(get_session)
) -> WfInstanceOut:
    inst = await session.get(WfInstance, instance_id)
    if inst is None:
        raise NotFoundError("流程实例不存在")
    return await _build_instance_out(session, inst)


async def _list_tasks_by_status(
    session: AsyncSession, assignee_id: str | None, statuses: tuple[str, ...]
) -> list[WfTaskOut]:
    stmt = (
        select(WfTask, WfInstance)
        .join(WfInstance, WfTask.instance_id == WfInstance.id)
        .where(WfTask.status.in_(statuses))
        .order_by(WfTask.created_at.desc())
    )
    if assignee_id:
        stmt = stmt.where(WfTask.assignee_id == assignee_id)
    rows = list((await session.execute(stmt)).all())
    names = await _user_name_map(session, {t.assignee_id for t, _ in rows})
    return [
        WfTaskOut(
            id=t.id,
            instance_id=t.instance_id,
            node_id=t.node_id,
            node_name=t.node_name,
            assignee_id=t.assignee_id,
            assignee_name=names.get(t.assignee_id),
            approval_mode=t.approval_mode,
            status=t.status,
            action_comment=t.action_comment,
            created_at=t.created_at,
            completed_at=t.completed_at,
            instance_title=inst.title,
            wf_key=inst.wf_key,
            wf_version=inst.wf_version,
            biz_type=inst.biz_type,
            biz_id=inst.biz_id,
        )
        for t, inst in rows
    ]


@router.get("/tasks/todo", response_model=list[WfTaskOut])
async def list_todo_tasks(
    assignee_id: str | None = Query(default=None),
    session: AsyncSession = Depends(get_session),
) -> list[WfTaskOut]:
    return await _list_tasks_by_status(session, assignee_id, ("PENDING",))


@router.get("/tasks/done", response_model=list[WfTaskOut])
async def list_done_tasks(
    assignee_id: str | None = Query(default=None),
    session: AsyncSession = Depends(get_session),
) -> list[WfTaskOut]:
    return await _list_tasks_by_status(session, assignee_id, ("APPROVED", "REJECTED", "DELEGATED"))


@router.post("/tasks/{task_id}/action", response_model=WfInstanceOut)
async def handle_task_action(
    task_id: str,
    payload: WfTaskActionRequest,
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> WfInstanceOut:
    task = await session.get(WfTask, task_id)
    if task is None:
        raise NotFoundError("审批任务不存在")
    if task.status != "PENDING":
        raise ConflictError("该审批任务已处理", code="TASK_ALREADY_PROCESSED")
    inst = await session.get(WfInstance, task.instance_id)
    if inst is None or inst.status != "RUNNING":
        raise ConflictError("流程实例已结束", code="INSTANCE_NOT_RUNNING")

    action = payload.action.upper()
    now = datetime.now(UTC)

    if action == "DELEGATE":
        if not payload.delegate_to_user_id:
            raise IAMError("转办必须指定目标审批人", code="MISSING_DELEGATE_USER", status_code=400)
        task.original_assignee_id = task.assignee_id
        task.assignee_id = payload.delegate_to_user_id
        task.action_comment = payload.comment or "已转办"
        await session.flush()
        return await _build_instance_out(session, inst)

    siblings = list(
        (
            await session.execute(
                select(WfTask).where(
                    WfTask.instance_id == inst.id,
                    WfTask.execution_token_id == task.execution_token_id,
                    WfTask.id != task.id,
                    WfTask.status == "PENDING",
                )
            )
        )
        .scalars()
        .all()
    )

    if action == "REJECT":
        task.status = "REJECTED"
        task.action_comment = payload.comment
        task.completed_at = now
        for s in siblings:
            s.status = "CANCELLED"
            s.completed_at = now
        inst.status = "REJECTED"
        inst.current_node_ids = []
        inst.finished_at = now
        await _sync_form_record_status(session, inst, "REJECTED")
    elif action == "APPROVE":
        task.status = "APPROVED"
        task.action_comment = payload.comment
        task.completed_at = now
        if task.approval_mode == "AND_SIGN" and siblings:
            # Wait for remaining co-signers
            pass
        else:
            for s in siblings:
                s.status = "CANCELLED"
                s.completed_at = now
            next_targets = _next_nodes(inst.frozen_graph_dsl, task.node_id, inst.variables or {})
            finished, active_ids = await _spawn_for_nodes(session, inst, next_targets)
            inst.current_node_ids = active_ids
            if finished:
                inst.status = "APPROVED"
                inst.finished_at = now
                await _sync_form_record_status(session, inst, "APPROVED")
    else:
        raise IAMError(f"不支持的审批动作: {action}", code="INVALID_ACTION", status_code=400)

    inst.row_version += 1
    await session.flush()
    await container.audit_service.append_log(
        session,
        tenant_id=inst.tenant_id,
        root_tenant_id=inst.root_tenant_id,
        actor_id=payload.actor_id,
        action=f"WF_TASK_{action}",
        resource_type="WF_TASK",
        resource_id=task.id,
        after_snapshot={"instance_id": inst.id, "node_name": task.node_name, "comment": payload.comment},
    )
    return await _build_instance_out(session, inst)


@router.post("/instances/{instance_id}/withdraw", response_model=WfInstanceOut)
async def withdraw_instance(
    instance_id: str,
    payload: WfWithdrawRequest,
    session: AsyncSession = Depends(get_session),
) -> WfInstanceOut:
    inst = await session.get(WfInstance, instance_id)
    if inst is None:
        raise NotFoundError("流程实例不存在")
    if inst.status != "RUNNING":
        raise ConflictError("仅运行中的流程可撤回", code="INSTANCE_NOT_RUNNING")
    now = datetime.now(UTC)
    pending = list(
        (
            await session.execute(
                select(WfTask).where(WfTask.instance_id == inst.id, WfTask.status == "PENDING")
            )
        )
        .scalars()
        .all()
    )
    for t in pending:
        t.status = "CANCELLED"
        t.action_comment = payload.comment or "发起人撤回"
        t.completed_at = now
    inst.status = "WITHDRAWN"
    inst.current_node_ids = []
    inst.finished_at = now
    await _sync_form_record_status(session, inst, "WITHDRAWN")
    await session.flush()
    return await _build_instance_out(session, inst)
