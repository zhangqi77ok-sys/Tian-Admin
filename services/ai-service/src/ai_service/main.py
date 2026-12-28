"""ai-service 的 FastAPI 应用：模型网关、多租户 RAG、MCP 代理网关与 HITL。

身份口径与下游服务一致：鉴权开启时租户/用户只认中间件注入的
签名 ctx，请求体声称值仅作一致性核对，不一致一律 403，杜绝
AI 混淆代理人跨集团操作；显式关闭鉴权的本地开发保持兼容。
"""

from __future__ import annotations

import hashlib
import math
import os
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request, status
from pydantic import BaseModel, Field
from tian_auth_sdk.context import ActorType, TenantContext
from tian_auth_sdk.service_auth import enforce_ctx_identity, install_service_auth
from tian_contracts.ai import (
    HitlApprovalTicket,
    McpToolCallRequest,
    McpToolCallResult,
    McpToolDefinition,
    ModelRouteSpec,
    RagChunk,
    RiskLevel,
    TenantTokenQuota,
)
from tian_contracts.events import DomainEventEnvelope, EventSubjects
from tian_contracts.plugins import PluginManifest, PluginMenuSpec, PluginRouteSpec, PluginTier
from tian_kernel.authz import AuthzViolationError, HybridAuthzEngine
from tian_kernel.messaging import EventBroker, build_event_broker
from tian_kernel.observability import FastORJSONResponse, attach_kernel_probes, configure_structured_logging

from ai_service.adapters.authz_snapshot import IamSnapshotResolver

AI_PLUGIN_MANIFEST = PluginManifest(
    plugin_id="ai-service",
    name="AI Gateway & MCP Agent Platform",
    version="0.2.0",
    tier=PluginTier.L2_MODULE,
    description=(
        "Pluggable multi-tenant LLM router, isolated RAG knowledge base, and MCP OBO Gateway."
    ),
    routes=[
        PluginRouteSpec(
            prefix="/ai-api/*", upstream_service="ai-service", upstream_port=8006, strip_prefix=True
        )
    ],
    menus=[
        PluginMenuSpec(
            code="ai_hub",
            title="AI 智能中枢",
            path="/ai",
            icon="sparkles",
            perm_code="ai:hub:view",
            sort_order=85,
        )
    ],
    permissions=["ai:hub:view", "ai:chat:invoke", "ai:rag:manage", "ai:mcp:invoke", "ai:hitl:approve"],
    subscribed_subjects=[EventSubjects.FORM_RECORD_SUBMITTED, EventSubjects.WORKFLOW_INSTANCE_FINISHED],
)


def _deterministic_embed(text: str, dims: int = 32) -> list[float]:
    """Zero-dependency deterministic character-ngram vector embedding for local/test RAG similarity."""
    vec = [0.0] * dims
    cleaned = text.lower().strip()
    if not cleaned:
        return vec
    tokens = cleaned.split()
    grams: list[str] = list(tokens)
    for tok in tokens:
        for i in range(max(1, len(tok) - 2)):
            grams.append(tok[i : i + 3])
    for g in grams:
        digest = hashlib.blake2b(g.encode("utf-8"), digest_size=4).digest()
        idx = int.from_bytes(digest, "big") % dims
        vec[idx] += 1.0
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


def _cosine_similarity(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    return sum(x * y for x, y in zip(a, b, strict=True))


class CompletionRequest(BaseModel):
    tenant_id: str
    prompt: str = Field(min_length=1)
    model_route_id: str | None = None
    estimated_tokens: int = Field(default=256, ge=1)


class RagIngestRequest(BaseModel):
    tenant_id: str
    root_tenant_id: str | None = None
    source_type: str = "FORM_RECORD"
    source_id: str
    title: str = ""
    content: str = Field(min_length=1)
    allowed_dept_ids: list[str] = Field(default_factory=list)
    allowed_roles: list[str] = Field(default_factory=list)


class RagSearchRequest(BaseModel):
    tenant_id: str
    query: str = Field(min_length=1)
    user_dept_ids: list[str] = Field(default_factory=list)
    user_roles: list[str] = Field(default_factory=list)
    top_k: int = Field(default=5, ge=1, le=20)


class McpInvokeEnvelope(BaseModel):
    tenant_id: str
    root_tenant_id: str | None = None
    agent_id: str
    acting_on_behalf_of: str | None = None
    human_permissions: list[str] = Field(default_factory=list)
    agent_tool_ceiling: list[str] | None = None
    request: McpToolCallRequest


class HitlResolveRequest(BaseModel):
    tenant_id: str
    reviewer_id: str
    decision: str  # APPROVED | REJECTED
    comment: str | None = None


class TextToFormRequest(BaseModel):
    tenant_id: str
    prompt: str = Field(min_length=2)


ToolExecutor = Callable[[dict[str, Any]], Awaitable[dict[str, Any]]]


def _verified_identity(
    request: Request,
    *,
    tenant_id: str,
    root_tenant_id: str | None = None,
    user_id: str | None = None,
) -> tuple[str, str | None, TenantContext | None]:
    """核对请求体声称的租户/集团/用户与已验证 ctx 是否一致。

    返回应实际使用的 (tenant_id, root_tenant_id, ctx)：普通用户
    一律以 ctx 覆盖声称值；SYSTEM 上下文可代任意租户执行、保留
    声称值；显式关闭鉴权的本地开发无 ctx，同样保留声称值。
    """
    ctx = enforce_ctx_identity(
        request, tenant_id=tenant_id, root_tenant_id=root_tenant_id, user_id=user_id
    )
    if ctx is None or ctx.actor_type == ActorType.SYSTEM:
        return tenant_id, root_tenant_id, ctx
    return ctx.effective_tenant_id, ctx.root_tenant_id, ctx


def create_ai_app(
    *,
    broker: EventBroker | None = None,
    valkey_url: str | None = None,
    snapshot_provider: Any = None,
) -> FastAPI:
    configure_structured_logging("ai-service")
    event_broker: EventBroker = broker or build_event_broker()
    authz = HybridAuthzEngine()
    # 工具权限/部门/角色只认 IAM 授权快照，请求体声称值仅作上限交集
    snapshot_resolver = IamSnapshotResolver(snapshot_provider)

    resolved_valkey = valkey_url if valkey_url is not None else os.getenv("VALKEY_URL", "").strip()
    valkey_client: Any = None
    if resolved_valkey:
        try:
            import redis.asyncio as aioredis

            valkey_client = aioredis.from_url(resolved_valkey, decode_responses=True)
        except Exception:
            valkey_client = None

    routes: dict[str, ModelRouteSpec] = {
        "default-llm": ModelRouteSpec(
            route_id="default-llm", provider="deepseek", model_name="deepseek-chat", weight=100
        ),
        "fallback-llm": ModelRouteSpec(
            route_id="fallback-llm", provider="openai-compat", model_name="qwen2.5-72b", weight=50
        ),
    }
    quotas: dict[str, TenantTokenQuota] = {}
    rag_chunks: list[RagChunk] = []
    hitl_tickets: dict[str, HitlApprovalTicket] = {}

    tool_defs: dict[str, McpToolDefinition] = {
        "forms.query": McpToolDefinition(
            name="forms.query",
            description="Query tenant dynamic form records within user data scope",
            required_permission="forms:record:read",
            risk_level=RiskLevel.LOW,
            requires_hitl=False,
        ),
        "forms.batch_update": McpToolDefinition(
            name="forms.batch_update",
            description="Batch mutate dynamic form records (requires HITL approval)",
            required_permission="forms:record:write",
            risk_level=RiskLevel.HIGH,
            requires_hitl=True,
        ),
    }

    async def _exec_forms_query(args: dict[str, Any]) -> dict[str, Any]:
        return {"matched": 1, "query": args}

    async def _exec_forms_batch_update(args: dict[str, Any]) -> dict[str, Any]:
        return {"updated": len(args.get("record_ids", [])), "fields": args.get("fields", {})}

    tool_executors: dict[str, ToolExecutor] = {
        "forms.query": _exec_forms_query,
        "forms.batch_update": _exec_forms_batch_update,
    }

    async def _persist_quota(q: TenantTokenQuota) -> None:
        if valkey_client is not None:
            try:
                await valkey_client.hset("tian:ai:quotas", q.tenant_id, q.model_dump_json())
            except Exception:
                pass

    async def _persist_chunk(ch: RagChunk) -> None:
        if valkey_client is not None:
            try:
                await valkey_client.rpush("tian:ai:rag_chunks", ch.model_dump_json())
            except Exception:
                pass

    async def _persist_ticket(t: HitlApprovalTicket) -> None:
        if valkey_client is not None:
            try:
                await valkey_client.hset("tian:ai:hitl_tickets", t.ticket_id, t.model_dump_json())
            except Exception:
                pass

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        if valkey_client is not None:
            try:
                raw_quotas = await valkey_client.hgetall("tian:ai:quotas")
                for tid, raw in raw_quotas.items():
                    quotas[tid] = TenantTokenQuota.model_validate_json(raw)
                raw_chunks = await valkey_client.lrange("tian:ai:rag_chunks", 0, -1)
                for raw in raw_chunks:
                    rag_chunks.append(RagChunk.model_validate_json(raw))
                raw_tickets = await valkey_client.hgetall("tian:ai:hitl_tickets")
                for tid, raw in raw_tickets.items():
                    hitl_tickets[tid] = HitlApprovalTicket.model_validate_json(raw)
            except Exception:
                pass
        try:
            yield
        finally:
            if valkey_client is not None:
                try:
                    await valkey_client.aclose()
                except Exception:
                    pass

    app = FastAPI(
        title="Tian-Admin v2 AI-Native Service",
        version="0.3.0",
        default_response_class=FastORJSONResponse,
        lifespan=lifespan,
    )
    install_service_auth(app)
    app.state.broker = event_broker
    app.state.quotas = quotas
    app.state.rag_chunks = rag_chunks
    app.state.hitl_tickets = hitl_tickets

    async def _ready() -> bool:
        return True

    attach_kernel_probes(app, service_name="ai-service", readiness_checks={"ai_gateway": _ready})

    # 挂载新一代分层 Tian Agent Harness 路由（与现有接口 100% 向后兼容）
    from ai_service.api.harness_router import build_harness_router

    harness_router, harness_registry = build_harness_router(
        hitl_tickets=hitl_tickets,
        persist_ticket_fn=_persist_ticket,
        snapshot_resolver=snapshot_resolver,
    )
    app.state.harness_registry = harness_registry
    app.include_router(harness_router)

    @app.get("/api/v1/ai/manifest")
    async def get_manifest() -> dict[str, Any]:
        return AI_PLUGIN_MANIFEST.model_dump(mode="json")

    @app.post("/api/v1/ai/quotas")
    async def set_quota(body: TenantTokenQuota, request: Request) -> dict[str, Any]:
        tenant_id, _, _ = _verified_identity(request, tenant_id=body.tenant_id)
        body = body.model_copy(update={"tenant_id": tenant_id})
        quotas[body.tenant_id] = body
        await _persist_quota(body)
        return body.model_dump(mode="json")

    @app.post("/api/v1/ai/completions")
    async def invoke_completion(body: CompletionRequest, request: Request) -> dict[str, Any]:
        body.tenant_id, _, _ = _verified_identity(request, tenant_id=body.tenant_id)
        quota = quotas.get(body.tenant_id) or TenantTokenQuota(tenant_id=body.tenant_id)
        if quota.used_today + body.estimated_tokens > quota.daily_limit:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"Tenant {body.tenant_id} exceeded daily AI token quota ({quota.daily_limit}).",
            )
        route = routes.get(body.model_route_id or "default-llm")
        if route is None or not route.enabled:
            route = next((r for r in routes.values() if r.enabled), None)
        if route is None:
            raise HTTPException(status_code=503, detail="No active LLM route configured.")

        updated = quota.model_copy(
            update={
                "used_today": quota.used_today + body.estimated_tokens,
                "used_month": quota.used_month + body.estimated_tokens,
            }
        )
        quotas[body.tenant_id] = updated
        await _persist_quota(updated)
        return {
            "route_id": route.route_id,
            "provider": route.provider,
            "model": route.model_name,
            "tokens_charged": body.estimated_tokens,
            "remaining_today": updated.daily_limit - updated.used_today,
            "reply": f"[{route.model_name}] Processed prompt ({len(body.prompt)} chars).",
        }

    @app.post("/api/v1/ai/rag/ingest", status_code=status.HTTP_201_CREATED)
    async def rag_ingest(body: RagIngestRequest, request: Request) -> dict[str, Any]:
        body.tenant_id, body.root_tenant_id, _ = _verified_identity(
            request, tenant_id=body.tenant_id, root_tenant_id=body.root_tenant_id
        )
        chunk = RagChunk(
            chunk_id=str(uuid.uuid4()),
            tenant_id=body.tenant_id,
            root_tenant_id=body.root_tenant_id or body.tenant_id,
            source_type=body.source_type,
            source_id=body.source_id,
            title=body.title,
            content=body.content,
            allowed_dept_ids=body.allowed_dept_ids,
            allowed_roles=body.allowed_roles,
            embedding=_deterministic_embed(f"{body.title} {body.content}"),
        )
        rag_chunks.append(chunk)
        await _persist_chunk(chunk)
        return {"chunk_id": chunk.chunk_id, "tenant_id": chunk.tenant_id}

    @app.post("/api/v1/ai/rag/search")
    async def rag_search(body: RagSearchRequest, request: Request) -> dict[str, Any]:
        """租户隔离的 RAG 检索：租户只认已验证 ctx，部门/角色做预过滤。"""
        body.tenant_id, _, _ = _verified_identity(request, tenant_id=body.tenant_id)
        resolved = await snapshot_resolver.resolve(
            request,
            claimed_dept_ids=body.user_dept_ids,
            claimed_roles=body.user_roles,
        )
        q_vec = _deterministic_embed(body.query)
        user_depts = set(resolved.dept_ids)
        user_roles = set(resolved.roles)
        is_super = "*" in resolved.permissions

        scored: list[tuple[float, RagChunk]] = []
        for ch in rag_chunks:
            # 严格租户边界：绝不泄漏跨租户分片
            if ch.tenant_id != body.tenant_id:
                continue
            if not is_super and ch.allowed_dept_ids and not (
                user_depts & set(ch.allowed_dept_ids)
            ):
                continue
            if not is_super and ch.allowed_roles and not (
                user_roles & set(ch.allowed_roles)
            ):
                continue
            score = _cosine_similarity(q_vec, ch.embedding)
            scored.append((score, ch))

        scored.sort(key=lambda item: item[0], reverse=True)
        top = scored[: body.top_k]
        return {
            "tenant_id": body.tenant_id,
            "items": [
                {
                    "chunk_id": ch.chunk_id,
                    "source_type": ch.source_type,
                    "source_id": ch.source_id,
                    "title": ch.title,
                    "content": ch.content,
                    "score": round(score, 4),
                }
                for score, ch in top
            ],
        }

    @app.get("/api/v1/ai/mcp/tools")
    async def list_mcp_tools() -> list[dict[str, Any]]:
        return [t.model_dump(mode="json") for t in tool_defs.values()]

    @app.post("/api/v1/ai/mcp/invoke")
    async def invoke_mcp_tool(body: McpInvokeEnvelope, request: Request) -> dict[str, Any]:
        body.tenant_id, body.root_tenant_id, verified_ctx = _verified_identity(
            request,
            tenant_id=body.tenant_id,
            root_tenant_id=body.root_tenant_id,
            user_id=body.acting_on_behalf_of,
        )
        if (
            verified_ctx is not None
            and verified_ctx.actor_type != ActorType.SYSTEM
            and not body.acting_on_behalf_of
        ):
            # 代理执行必须绑定终端用户：未声称时以已验证 ctx 用户为准
            body.acting_on_behalf_of = verified_ctx.user_id
        tool = tool_defs.get(body.request.tool_name)
        if tool is None:
            raise HTTPException(status_code=404, detail=f"MCP tool {body.request.tool_name!r} not found.")

        rtid = body.root_tenant_id or body.tenant_id
        ctx = TenantContext(
            user_id=body.agent_id,
            actor_tenant_id=body.tenant_id,
            effective_tenant_id=body.tenant_id,
            root_tenant_id=rtid,
            effective_tenant_path=f"/{rtid}/",
            db_shard_key="default",
            perm_version=1,
            trace_id=uuid.uuid4().hex,
            actor_type=ActorType.AI_AGENT,
            acting_on_behalf_of=body.acting_on_behalf_of,
            agent_tool_ceiling=body.agent_tool_ceiling,
        )

        resolved = await snapshot_resolver.resolve(
            request, claimed_permissions=body.human_permissions
        )
        try:
            await authz.authorize(
                ctx,
                permission=tool.required_permission,
                granted_permissions=set(resolved.permissions),
                tool_name=tool.name,
            )
        except AuthzViolationError as exc:
            return McpToolCallResult(
                tool_name=tool.name,
                status="DENIED",
                reason=f"{exc.code}: {exc.reason}",
            ).model_dump(mode="json")

        # 高危变更先挂起等待 HITL 审批（Temporal/Workflow 集成）
        if tool.requires_hitl:
            ticket = HitlApprovalTicket(
                ticket_id=str(uuid.uuid4()),
                tenant_id=body.tenant_id,
                agent_id=body.agent_id,
                acting_on_behalf_of=str(body.acting_on_behalf_of),
                tool_name=tool.name,
                arguments=body.request.arguments,
                status="PENDING",
            )
            hitl_tickets[ticket.ticket_id] = ticket
            await _persist_ticket(ticket)
            await event_broker.publish(
                DomainEventEnvelope(
                    subject=EventSubjects.AI_HITL_REQUESTED,
                    root_tenant_id=rtid,
                    tenant_id=body.tenant_id,
                    actor_id=body.agent_id,
                    source_service="ai-service",
                    payload=ticket.model_dump(mode="json"),
                )
            )
            return McpToolCallResult(
                tool_name=tool.name,
                status="HITL_PENDING",
                hitl_ticket_id=ticket.ticket_id,
                reason="High-risk AI mutation suspended pending human approval.",
            ).model_dump(mode="json")

        output = await tool_executors[tool.name](body.request.arguments)
        return McpToolCallResult(tool_name=tool.name, status="COMPLETED", output=output).model_dump(
            mode="json"
        )

    @app.post("/api/v1/ai/hitl/{ticket_id}/resolve")
    async def resolve_hitl(
        ticket_id: str, body: HitlResolveRequest, request: Request
    ) -> dict[str, Any]:
        body.tenant_id, _, _ = _verified_identity(
            request, tenant_id=body.tenant_id, user_id=body.reviewer_id
        )
        ticket = hitl_tickets.get(ticket_id)
        if ticket is None or ticket.tenant_id != body.tenant_id:
            raise HTTPException(status_code=404, detail="HITL approval ticket not found.")
        if ticket.status != "PENDING":
            raise HTTPException(status_code=409, detail=f"Ticket already {ticket.status}.")
        decision = body.decision.upper()
        if decision not in {"APPROVED", "REJECTED"}:
            raise HTTPException(status_code=422, detail="decision must be APPROVED or REJECTED.")

        resolved = ticket.model_copy(
            update={
                "status": decision,
                "reviewer_id": body.reviewer_id,
                "review_comment": body.comment,
                "resolved_at": datetime.now(UTC),
            }
        )
        hitl_tickets[ticket_id] = resolved
        await _persist_ticket(resolved)
        execution_output: dict[str, Any] = {}
        if decision == "APPROVED":
            execution_output = await tool_executors[ticket.tool_name](ticket.arguments)

        await event_broker.publish(
            DomainEventEnvelope(
                subject=EventSubjects.AI_HITL_RESOLVED,
                root_tenant_id=ticket.tenant_id,
                tenant_id=ticket.tenant_id,
                actor_id=body.reviewer_id,
                source_service="ai-service",
                payload={"ticket_id": ticket_id, "status": decision, "output": execution_output},
            )
        )
        return {
            "ticket": resolved.model_dump(mode="json"),
            "execution_output": execution_output,
        }

    @app.post("/api/v1/ai/forms/generate")
    async def text_to_formily(body: TextToFormRequest, request: Request) -> dict[str, Any]:
        """由自然语言需求生成 Formily JSON Schema 初稿与弹性槽位映射。"""
        body.tenant_id, _, _ = _verified_identity(request, tenant_id=body.tenant_id)
        props: dict[str, Any] = {
            "title": {"type": "string", "title": "标题"},
            "description": {"type": "string", "title": "详细说明"},
        }
        str_slots = {"str_1": "title"}
        num_slots: dict[str, str] = {}
        if any(k in body.prompt for k in ("金额", "费用", "报销", "budget", "amount")):
            props["amount"] = {"type": "number", "title": "金额"}
            num_slots["num_1"] = "amount"
        if any(k in body.prompt for k in ("优先级", "紧急", "priority")):
            props["priority"] = {"type": "string", "title": "优先级", "enum": ["LOW", "MEDIUM", "HIGH"]}
            str_slots["str_2"] = "priority"
        return {
            "tenant_id": body.tenant_id,
            "json_schema": {"type": "object", "properties": props, "required": ["title"]},
            "index_mapping": {"str_slots": str_slots, "num_slots": num_slots, "dt_slots": {}},
        }

    @app.get("/api/v1/ai/hitl")
    async def list_hitl(request: Request, tenant_id: str = Query(...)) -> list[dict[str, Any]]:
        tenant_id, _, _ = _verified_identity(request, tenant_id=tenant_id)
        return [t.model_dump(mode="json") for t in hitl_tickets.values() if t.tenant_id == tenant_id]

    return app
