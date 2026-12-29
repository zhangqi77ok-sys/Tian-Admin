"""FastAPI app for workflow-service: Durable Approvals, Flat Todo Read-Model, SoD & ReBAC."""

from __future__ import annotations

import os
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from tian_auth_sdk.context import ActorType, TenantContext, get_tenant_context, tenant_context_scope
from tian_auth_sdk.pool import pool_kwargs
from tian_auth_sdk.rls import attach_pg_rls_listener, system_bypass_scope
from tian_auth_sdk.service_auth import (
    enforce_ctx_identity,
    install_service_auth,
    require_system_ctx,
)
from tian_contracts.events import DomainEventEnvelope, EventSubjects
from tian_contracts.forms import FormRecordSubmittedPayload
from tian_contracts.workflows import RebacRelationTuple, WorkflowFinishedPayload
from tian_kernel.authz import InMemoryRebacProvider, RebacProvider
from tian_kernel.messaging import EventBroker, NatsJetStreamBroker, build_event_broker
from tian_kernel.observability import FastORJSONResponse, attach_kernel_probes, configure_structured_logging

from workflow_service.models import WfActionLog, WfDefinition, WfInstance, WfTodoTask, WorkflowBase


class WfDefCreate(BaseModel):
    tenant_id: str
    root_tenant_id: str | None = None
    wf_key: str = Field(min_length=2, max_length=64)
    name: str = Field(min_length=1, max_length=200)
    form_key: str | None = None
    graph_dsl: dict[str, Any] = Field(default_factory=dict)


class WfStartRequest(BaseModel):
    tenant_id: str
    root_tenant_id: str | None = None
    wf_key: str
    biz_type: str = "FORM_RECORD"
    biz_id: str
    title: str
    initiator_id: str
    variables: dict[str, Any] = Field(default_factory=dict)


class TaskActionRequest(BaseModel):
    tenant_id: str
    actor_id: str
    action: str  # APPROVE | REJECT | ADD_SIGN | TRANSFER | CC
    comment: str | None = None
    target_user_id: str | None = None


def _get_nodes_and_edges(graph: dict[str, Any]) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
    nodes = {str(n["id"]): n for n in (graph.get("nodes") or []) if "id" in n}
    edges = list(graph.get("edges") or [])
    return nodes, edges


def _next_nodes(node_id: str, edges: list[dict[str, Any]]) -> list[str]:
    return [str(e["target"]) for e in edges if str(e.get("source")) == node_id]


def create_workflow_app(
    *,
    engine: AsyncEngine | None = None,
    database_url: str | None = None,
    broker: EventBroker | None = None,
    rebac: RebacProvider | None = None,
    auto_create_schema: bool = False,
) -> FastAPI:
    configure_structured_logging("workflow-service")
    owns_engine = engine is None
    url = database_url or os.getenv(
        "WORKFLOW_DATABASE_URL",
        "postgresql+asyncpg://ehs@pgbouncer:6432/tian_workflow_db",
    )
    db_engine = engine or create_async_engine(url, **pool_kwargs(url))
    attach_pg_rls_listener(db_engine)
    session_factory = async_sessionmaker(db_engine, expire_on_commit=False)
    event_broker: EventBroker = broker or build_event_broker()
    rebac_provider: RebacProvider = rebac or InMemoryRebacProvider()

    async def _spawn_node_tasks(
        session: AsyncSession,
        inst: WfInstance,
        node: dict[str, Any],
    ) -> list[WfTodoTask]:
        data = node.get("data") or {}
        assignees = list(data.get("assignees") or data.get("assigneeIds") or [])
        approval_mode = str(data.get("approval_mode") or data.get("approvalMode") or "OR_SIGN").upper()
        sla_minutes = data.get("sla_minutes")
        escalation_uid = data.get("escalation_assignee_id")
        sla_due = datetime.now(UTC) + timedelta(minutes=int(sla_minutes)) if sla_minutes else None
        created: list[WfTodoTask] = []
        for uid in assignees:
            task = WfTodoTask(
                tenant_id=inst.tenant_id,
                root_tenant_id=inst.root_tenant_id,
                instance_id=inst.id,
                biz_type=inst.biz_type,
                biz_id=inst.biz_id,
                title=inst.title,
                initiator_id=inst.initiator_id,
                node_id=str(node["id"]),
                node_name=str(data.get("label") or node["id"]),
                assignee_id=str(uid),
                approval_mode=approval_mode,
                status="PENDING",
                sla_due_at=sla_due,
                escalation_assignee_id=str(escalation_uid) if escalation_uid else None,
            )
            session.add(task)
            created.append(task)
            await rebac_provider.grant(
                RebacRelationTuple(
                    tenant_id=inst.tenant_id,
                    subject=f"user:{uid}",
                    relation="approver",
                    object_ref=f"{inst.biz_type.lower()}:{inst.biz_id}",
                )
            )
        inst.current_node_id = str(node["id"])
        return created

    async def _finish_instance(session: AsyncSession, inst: WfInstance, final_status: str) -> None:
        inst.status = final_status
        inst.current_node_id = None
        inst.finished_at = datetime.now(UTC)
        await session.commit()
        payload = WorkflowFinishedPayload(
            instance_id=inst.id,
            tenant_id=inst.tenant_id,
            root_tenant_id=inst.root_tenant_id,
            wf_key=inst.wf_key,
            biz_type=inst.biz_type,
            biz_id=inst.biz_id,
            final_status=final_status,
            variables=inst.variables,
        )
        await event_broker.publish(
            DomainEventEnvelope(
                subject=EventSubjects.WORKFLOW_INSTANCE_FINISHED,
                root_tenant_id=inst.root_tenant_id,
                tenant_id=inst.tenant_id,
                source_service="workflow-service",
                payload=payload.model_dump(mode="json"),
            )
        )

    async def _start_workflow_internal(req: WfStartRequest) -> dict[str, Any]:
        # 事件触发时无中间件 ctx：按事件声明的租户绑定上下文，
        # RLS 只放行该集团；HTTP 入口已有已验证 ctx 时不覆盖。
        if get_tenant_context() is None:
            root = req.root_tenant_id or req.tenant_id
            ctx = TenantContext(
                user_id=req.initiator_id,
                actor_tenant_id=req.tenant_id,
                effective_tenant_id=req.tenant_id,
                root_tenant_id=root,
                effective_tenant_path=f"/{root}/",
                db_shard_key="default",
                perm_version=1,
                trace_id=uuid.uuid4().hex,
            )
            with tenant_context_scope(ctx):
                return await _start_workflow_txn(req)
        return await _start_workflow_txn(req)

    async def _start_workflow_txn(req: WfStartRequest) -> dict[str, Any]:
        async with session_factory() as session:
            defn = (
                await session.execute(
                    select(WfDefinition)
                    .where(
                        WfDefinition.tenant_id == req.tenant_id,
                        WfDefinition.wf_key == req.wf_key,
                        WfDefinition.is_published.is_(True),
                    )
                    .order_by(desc(WfDefinition.version))
                    .limit(1)
                )
            ).scalar_one_or_none()
            if defn is None:
                raise HTTPException(status_code=404, detail=f"Published workflow {req.wf_key!r} not found.")

            inst = WfInstance(
                temporal_workflow_id=f"wf-{req.tenant_id}-{uuid.uuid4().hex[:12]}",
                tenant_id=req.tenant_id,
                root_tenant_id=req.root_tenant_id or req.tenant_id,
                wf_def_id=defn.id,
                wf_key=defn.wf_key,
                wf_version=defn.version,
                frozen_graph_dsl=defn.graph_dsl,
                biz_type=req.biz_type,
                biz_id=req.biz_id,
                title=req.title,
                initiator_id=req.initiator_id,
                status="RUNNING",
                variables=req.variables,
            )
            session.add(inst)
            await session.flush()

            nodes, edges = _get_nodes_and_edges(defn.graph_dsl)
            start_node = next((n for n in nodes.values() if n.get("type") == "start"), None)
            next_ids = _next_nodes(str(start_node["id"]), edges) if start_node else []
            first_node = nodes.get(next_ids[0]) if next_ids else None

            if first_node is None or first_node.get("type") == "end":
                await _finish_instance(session, inst, "APPROVED")
                tasks_out: list[dict[str, Any]] = []
            else:
                tasks = await _spawn_node_tasks(session, inst, first_node)
                session.add(
                    WfActionLog(
                        tenant_id=inst.tenant_id,
                        instance_id=inst.id,
                        actor_id=req.initiator_id,
                        action="START",
                        comment="Workflow instance started",
                    )
                )
                await session.commit()
                tasks_out = [
                    {"id": t.id, "assignee_id": t.assignee_id, "node_name": t.node_name} for t in tasks
                ]

            return {
                "id": inst.id,
                "temporal_workflow_id": inst.temporal_workflow_id,
                "status": inst.status,
                "current_node_id": inst.current_node_id,
                "tasks": tasks_out,
            }

    async def _on_form_submitted(envelope: DomainEventEnvelope) -> None:
        payload = FormRecordSubmittedPayload.model_validate(envelope.payload)
        if not payload.start_workflow:
            return
        wf_key = payload.wf_key or payload.form_key
        try:
            await _start_workflow_internal(
                WfStartRequest(
                    tenant_id=payload.tenant_id,
                    root_tenant_id=payload.root_tenant_id,
                    wf_key=wf_key,
                    biz_type="FORM_RECORD",
                    biz_id=payload.record_id,
                    title=payload.title,
                    initiator_id=payload.reporter_id,
                    variables=payload.form_data,
                )
            )
        except HTTPException:
            # No matching published workflow for this form_key
            return

    event_broker.subscribe(
        EventSubjects.FORM_RECORD_SUBMITTED,
        _on_form_submitted,
        consumer_group="workflow-service-form-trigger",
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        if auto_create_schema:
            # 建表是无 ctx 的系统路径，显式 bypass
            with system_bypass_scope():
                async with db_engine.begin() as conn:
                    await conn.run_sync(WorkflowBase.metadata.create_all)
        if isinstance(event_broker, NatsJetStreamBroker):
            await event_broker.connect()
        try:
            yield
        finally:
            if isinstance(event_broker, NatsJetStreamBroker):
                await event_broker.close()
            if owns_engine:
                await db_engine.dispose()

    app = FastAPI(
        title="Tian-Admin v2 Workflow Service",
        version="0.2.0",
        default_response_class=FastORJSONResponse,
        lifespan=lifespan,
    )
    install_service_auth(app)
    app.state.broker = event_broker
    app.state.rebac = rebac_provider

    async def _db_ready() -> bool:
        # 就绪探针是无 ctx 的系统检查，显式 bypass
        with system_bypass_scope():
            async with db_engine.connect() as conn:
                await conn.execute(select(1))
        return True

    attach_kernel_probes(app, service_name="workflow-service", readiness_checks={"postgres": _db_ready})

    @app.post("/api/v1/workflows/definitions", status_code=status.HTTP_201_CREATED)
    async def create_definition(request: Request, body: WfDefCreate) -> dict[str, Any]:
        # 身份只认签名 ctx：请求体声称的租户不一致即拒绝，并以 ctx 覆盖
        auth_ctx = enforce_ctx_identity(
            request, tenant_id=body.tenant_id, root_tenant_id=body.root_tenant_id
        )
        if auth_ctx is not None and auth_ctx.actor_type != ActorType.SYSTEM:
            body.tenant_id = auth_ctx.effective_tenant_id
            body.root_tenant_id = auth_ctx.root_tenant_id
        async with session_factory() as session:
            max_ver = (
                await session.execute(
                    select(func.max(WfDefinition.version)).where(
                        WfDefinition.tenant_id == body.tenant_id,
                        WfDefinition.wf_key == body.wf_key,
                    )
                )
            ).scalar_one_or_none() or 0
            defn = WfDefinition(
                tenant_id=body.tenant_id,
                root_tenant_id=body.root_tenant_id or body.tenant_id,
                wf_key=body.wf_key,
                version=max_ver + 1,
                name=body.name,
                form_key=body.form_key,
                graph_dsl=body.graph_dsl,
                is_published=True,
            )
            session.add(defn)
            await session.commit()
            await session.refresh(defn)
            return {"id": defn.id, "wf_key": defn.wf_key, "version": defn.version, "name": defn.name}

    @app.post("/api/v1/workflows/instances", status_code=status.HTTP_201_CREATED)
    async def start_instance(request: Request, body: WfStartRequest) -> dict[str, Any]:
        # 发起人只认签名 ctx，禁止冒充他人发起或跨集团启动流程；
        # 事件触发的内部启动走 _start_workflow_internal，不经此入口
        auth_ctx = enforce_ctx_identity(
            request,
            tenant_id=body.tenant_id,
            root_tenant_id=body.root_tenant_id,
            user_id=body.initiator_id,
        )
        if auth_ctx is not None and auth_ctx.actor_type != ActorType.SYSTEM:
            body.tenant_id = auth_ctx.effective_tenant_id
            body.root_tenant_id = auth_ctx.root_tenant_id
            body.initiator_id = auth_ctx.user_id
        return await _start_workflow_internal(body)

    @app.get("/api/v1/workflows/tasks/todo")
    async def list_todo_tasks(
        request: Request,
        tenant_id: str = Query(...),
        assignee_id: str = Query(...),
        status_filter: str = Query(default="PENDING", alias="status"),
        limit: int = Query(default=50, ge=1, le=200),
    ) -> list[dict[str, Any]]:
        """Flat read-model query indexed on (tenant_id, assignee_id, status, created_at)."""
        # 待办只查本人：assignee 声称值必须与签名 ctx 一致
        enforce_ctx_identity(request, tenant_id=tenant_id, user_id=assignee_id)
        async with session_factory() as session:
            rows = (
                (
                    await session.execute(
                        select(WfTodoTask)
                        .where(
                            WfTodoTask.tenant_id == tenant_id,
                            WfTodoTask.assignee_id == assignee_id,
                            WfTodoTask.status == status_filter,
                        )
                        .order_by(desc(WfTodoTask.created_at))
                        .limit(limit)
                    )
                )
                .scalars()
                .all()
            )
            return [
                {
                    "id": t.id,
                    "instance_id": t.instance_id,
                    "biz_type": t.biz_type,
                    "biz_id": t.biz_id,
                    "title": t.title,
                    "initiator_id": t.initiator_id,
                    "node_id": t.node_id,
                    "node_name": t.node_name,
                    "assignee_id": t.assignee_id,
                    "approval_mode": t.approval_mode,
                    "status": t.status,
                    "sla_due_at": t.sla_due_at,
                }
                for t in rows
            ]

    @app.post("/api/v1/workflows/tasks/{task_id}/action")
    async def act_on_task(
        request: Request, task_id: str, body: TaskActionRequest
    ) -> dict[str, Any]:
        # 处理人只认签名 ctx，禁止冒充审批人通过/驳回/转办
        auth_ctx = enforce_ctx_identity(
            request, tenant_id=body.tenant_id, user_id=body.actor_id
        )
        if auth_ctx is not None and auth_ctx.actor_type != ActorType.SYSTEM:
            body.tenant_id = auth_ctx.effective_tenant_id
            body.actor_id = auth_ctx.user_id
        action = body.action.upper()
        async with session_factory() as session:
            task = (
                await session.execute(
                    select(WfTodoTask).where(WfTodoTask.id == task_id, WfTodoTask.tenant_id == body.tenant_id)
                )
            ).scalar_one_or_none()
            if task is None:
                raise HTTPException(status_code=404, detail="Workflow task not found.")
            if task.status != "PENDING":
                raise HTTPException(status_code=409, detail=f"Task already {task.status}.")
            if task.assignee_id != body.actor_id:
                raise HTTPException(status_code=403, detail="Only the assigned user can act on this task.")

            inst = await session.get(WfInstance, task.instance_id)
            if inst is None:
                raise HTTPException(status_code=404, detail="Workflow instance not found.")

            # Dynamic SoD: initiator cannot self-approve
            if action == "APPROVE" and body.actor_id == inst.initiator_id:
                raise HTTPException(
                    status_code=403,
                    detail="Dynamic SoD violation: workflow initiator cannot self-approve.",
                )

            obj_ref = f"{inst.biz_type.lower()}:{inst.biz_id}"

            if action == "ADD_SIGN":
                if not body.target_user_id:
                    raise HTTPException(status_code=422, detail="target_user_id required for ADD_SIGN.")
                extra = WfTodoTask(
                    tenant_id=inst.tenant_id,
                    root_tenant_id=inst.root_tenant_id,
                    instance_id=inst.id,
                    biz_type=inst.biz_type,
                    biz_id=inst.biz_id,
                    title=inst.title,
                    initiator_id=inst.initiator_id,
                    node_id=task.node_id,
                    node_name=f"{task.node_name} (加签)",
                    assignee_id=body.target_user_id,
                    approval_mode="AND_SIGN",
                    status="PENDING",
                )
                task.approval_mode = "AND_SIGN"
                session.add(extra)
                await rebac_provider.grant(
                    RebacRelationTuple(
                        tenant_id=inst.tenant_id,
                        subject=f"user:{body.target_user_id}",
                        relation="approver",
                        object_ref=obj_ref,
                    )
                )
                session.add(
                    WfActionLog(
                        tenant_id=inst.tenant_id,
                        instance_id=inst.id,
                        task_id=task.id,
                        actor_id=body.actor_id,
                        action="ADD_SIGN",
                        comment=f"Added approver {body.target_user_id}",
                    )
                )
                await session.commit()
                return {"status": "ADD_SIGNED", "added_task_id": extra.id, "instance_status": inst.status}

            if action == "TRANSFER":
                if not body.target_user_id:
                    raise HTTPException(status_code=422, detail="target_user_id required for TRANSFER.")
                task.original_assignee_id = task.assignee_id
                task.assignee_id = body.target_user_id
                await rebac_provider.grant(
                    RebacRelationTuple(
                        tenant_id=inst.tenant_id,
                        subject=f"user:{body.target_user_id}",
                        relation="approver",
                        object_ref=obj_ref,
                    )
                )
                session.add(
                    WfActionLog(
                        tenant_id=inst.tenant_id,
                        instance_id=inst.id,
                        task_id=task.id,
                        actor_id=body.actor_id,
                        action="TRANSFER",
                        comment=f"Transferred to {body.target_user_id}",
                    )
                )
                await session.commit()
                return {"status": "TRANSFERRED", "new_assignee_id": body.target_user_id}

            if action == "CC":
                if not body.target_user_id:
                    raise HTTPException(status_code=422, detail="target_user_id required for CC.")
                await rebac_provider.grant(
                    RebacRelationTuple(
                        tenant_id=inst.tenant_id,
                        subject=f"user:{body.target_user_id}",
                        relation="cc",
                        object_ref=obj_ref,
                    )
                )
                session.add(
                    WfActionLog(
                        tenant_id=inst.tenant_id,
                        instance_id=inst.id,
                        task_id=task.id,
                        actor_id=body.actor_id,
                        action="CC",
                        comment=f"CC granted to {body.target_user_id}",
                    )
                )
                await session.commit()
                return {"status": "CC_GRANTED", "cc_user_id": body.target_user_id}

            if action == "REJECT":
                task.status = "REJECTED"
                task.action_comment = body.comment
                task.completed_at = datetime.now(UTC)
                siblings = (
                    (
                        await session.execute(
                            select(WfTodoTask).where(
                                WfTodoTask.instance_id == inst.id,
                                WfTodoTask.status == "PENDING",
                                WfTodoTask.id != task.id,
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                for s in siblings:
                    s.status = "CANCELLED"
                session.add(
                    WfActionLog(
                        tenant_id=inst.tenant_id,
                        instance_id=inst.id,
                        task_id=task.id,
                        actor_id=body.actor_id,
                        action="REJECT",
                        comment=body.comment,
                    )
                )
                await _finish_instance(session, inst, "REJECTED")
                return {"status": "REJECTED", "instance_status": inst.status}

            if action == "APPROVE":
                task.status = "APPROVED"
                task.action_comment = body.comment
                task.completed_at = datetime.now(UTC)
                session.add(
                    WfActionLog(
                        tenant_id=inst.tenant_id,
                        instance_id=inst.id,
                        task_id=task.id,
                        actor_id=body.actor_id,
                        action="APPROVE",
                        comment=body.comment,
                    )
                )

                siblings = (
                    (
                        await session.execute(
                            select(WfTodoTask).where(
                                WfTodoTask.instance_id == inst.id,
                                WfTodoTask.node_id == task.node_id,
                                WfTodoTask.status == "PENDING",
                                WfTodoTask.id != task.id,
                            )
                        )
                    )
                    .scalars()
                    .all()
                )

                if task.approval_mode == "AND_SIGN" and siblings:
                    await session.commit()
                    return {
                        "status": "APPROVED",
                        "instance_status": inst.status,
                        "remaining_signers": len(siblings),
                    }

                # OR_SIGN or last AND_SIGN signer -> cancel any remaining siblings & advance DAG
                for s in siblings:
                    s.status = "CANCELLED"

                nodes, edges = _get_nodes_and_edges(inst.frozen_graph_dsl)
                next_ids = _next_nodes(task.node_id, edges)
                next_node = nodes.get(next_ids[0]) if next_ids else None
                if next_node is None or next_node.get("type") == "end":
                    await _finish_instance(session, inst, "APPROVED")
                else:
                    await _spawn_node_tasks(session, inst, next_node)
                    await session.commit()
                return {
                    "status": "APPROVED",
                    "instance_status": inst.status,
                    "current_node_id": inst.current_node_id,
                }

            raise HTTPException(status_code=422, detail=f"Unsupported action {action!r}.")

    @app.post("/api/v1/workflows/sla/escalate")
    async def escalate_overdue_tasks(
        request: Request, now_iso: str | None = Query(default=None)
    ) -> dict[str, Any]:
        """SLA timeout escalation endpoint (called by scheduler-service or Temporal timer)."""
        # 跨租户扫描升级是系统任务，普通登录用户不得触发
        require_system_ctx(request)
        now = datetime.fromisoformat(now_iso.replace("Z", "+00:00")) if now_iso else datetime.now(UTC)
        escalated: list[str] = []
        async with session_factory() as session:
            overdue = (
                (
                    await session.execute(
                        select(WfTodoTask).where(
                            WfTodoTask.status == "PENDING",
                            WfTodoTask.sla_due_at.is_not(None),
                            WfTodoTask.sla_due_at <= now,
                            WfTodoTask.escalation_assignee_id.is_not(None),
                        )
                    )
                )
                .scalars()
                .all()
            )
            for t in overdue:
                t.original_assignee_id = t.assignee_id
                t.assignee_id = str(t.escalation_assignee_id)
                t.sla_due_at = None
                session.add(
                    WfActionLog(
                        tenant_id=t.tenant_id,
                        instance_id=t.instance_id,
                        task_id=t.id,
                        actor_id="system-sla",
                        action="SLA_ESCALATE",
                        comment=f"Escalated to {t.assignee_id}",
                    )
                )
                await rebac_provider.grant(
                    RebacRelationTuple(
                        tenant_id=t.tenant_id,
                        subject=f"user:{t.assignee_id}",
                        relation="approver",
                        object_ref=f"{t.biz_type.lower()}:{t.biz_id}",
                    )
                )
                escalated.append(t.id)
            await session.commit()
        return {"escalated_count": len(escalated), "task_ids": escalated}

    return app
