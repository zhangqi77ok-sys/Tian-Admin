"""Tests for v2 microkernel: 3-tier plugins, parent-child 4D AuthZ + ReBAC, and HTTP client."""

from __future__ import annotations

import uuid

import httpx
import pytest
from fastapi import FastAPI, Request, Response
from tian_auth_sdk.context import ActorType, TenantContext, tenant_context_scope
from tian_auth_sdk.pep import INTERNAL_CONTEXT_HEADER
from tian_auth_sdk.token import verify_internal_context
from tian_contracts.plugins import PluginManifest, PluginMenuSpec, PluginRouteSpec, PluginStatus, PluginTier
from tian_contracts.workflows import RebacRelationTuple
from tian_kernel.authz import (
    AuthzViolationError,
    HybridAuthzEngine,
    InMemoryRebacProvider,
    evaluate_parent_child_tenant_access,
)
from tian_kernel.http_client import BaseServiceClient
from tian_kernel.messaging import InMemoryEventBroker
from tian_kernel.plugins import (
    ModulePluginRegistry,
    PluginError,
    PluginSandboxTimeoutError,
    SpiRegistry,
    SubprocessPluginSandbox,
)


async def test_three_tier_hot_pluggable_plugins_spi_module_and_sandbox() -> None:
    # L1 SPI hot swap
    notify_spi: SpiRegistry[object] = SpiRegistry("notification")
    notify_spi.register("email", {"driver": "smtp"}, priority=10)
    notify_spi.register("wecom", {"driver": "wecom"}, priority=5)
    assert [name for name, _ in notify_spi.list_enabled()] == ["wecom", "email"]
    notify_spi.set_enabled("wecom", False)
    assert [name for name, _ in notify_spi.list_enabled()] == ["email"]

    # L2 Business Module hot registration & disable
    broker = InMemoryEventBroker()
    mod_reg = ModulePluginRegistry(broker=broker)
    manifest = PluginManifest(
        plugin_id="ehs-plugin",
        name="EHS Safety Module",
        version="1.0.0",
        tier=PluginTier.L2_MODULE,
        routes=[PluginRouteSpec(prefix="/ehs-api/*", upstream_service="ehs-service", upstream_port=8010)],
        menus=[PluginMenuSpec(code="ehs_home", title="安全隐患", path="/ehs", perm_code="ehs:view")],
        permissions=["ehs:view", "ehs:edit"],
    )
    await mod_reg.register_module(manifest)
    assert len(mod_reg.active_routes()) == 1
    assert mod_reg.active_permissions() == ["ehs:edit", "ehs:view"]
    await mod_reg.set_status("ehs-plugin", PluginStatus.DISABLED)
    assert mod_reg.active_routes() == []
    assert mod_reg.active_menus() == []

    # L3 Out-of-process sandbox execution, crash isolation, and timeout containment
    sandbox = SubprocessPluginSandbox(timeout_seconds=1.5)
    res = await sandbox.execute(
        "def decode(p):\n    return {'temp_c': round(p['raw'] / 10.0, 1)}\n", "decode", {"raw": 365}
    )
    assert res == {"temp_c": 36.5}

    with pytest.raises(PluginError):
        await sandbox.execute("def decode(p):\n    raise ValueError('bad packet')\n", "decode", {})

    with pytest.raises(PluginSandboxTimeoutError):
        await sandbox.execute("def decode(p):\n    while True:\n        pass\n", "decode", {})


async def test_parent_child_tenant_drilldown_write_pinning_and_4d_hybrid_authz() -> None:
    group_ctx = TenantContext(
        user_id="u_group_admin",
        actor_tenant_id="t_group",
        effective_tenant_id="t_group",
        root_tenant_id="t_group",
        effective_tenant_path="/t_group/",
        db_shard_key="default",
        perm_version=1,
        trace_id=uuid.uuid4().hex,
        allow_subtree_read=True,
        write_tenant_id="t_group",
    )

    # Parent -> Child read drilldown succeeds when child allows drilldown
    pol = evaluate_parent_child_tenant_access(
        group_ctx,
        target_tenant_id="t_plant_a",
        target_tenant_path="/t_group/t_east/t_plant_a/",
        target_allow_group_drilldown=True,
        is_write=False,
    )
    assert pol.can_read_subtree is True

    # Parent -> Child read denied when child opts out of drilldown
    with pytest.raises(AuthzViolationError) as exc_info:
        evaluate_parent_child_tenant_access(
            group_ctx,
            target_tenant_id="t_plant_secret",
            target_tenant_path="/t_group/t_plant_secret/",
            target_allow_group_drilldown=False,
            is_write=False,
        )
    assert exc_info.value.code == "TENANT_DRILLDOWN_DENIED"

    # Strict write-pinning: parent cannot ambiguously write into child tenant
    with pytest.raises(AuthzViolationError) as write_exc:
        evaluate_parent_child_tenant_access(
            group_ctx,
            target_tenant_id="t_plant_a",
            target_tenant_path="/t_group/t_east/t_plant_a/",
            is_write=True,
        )
    assert write_exc.value.code == "WRITE_TENANT_PIN_VIOLATION"

    # 4D Hybrid AuthZ: RBAC + Deny-First + ReBAC add-sign + Dynamic SoD + AI OBO
    rebac = InMemoryRebacProvider()
    engine = HybridAuthzEngine(rebac=rebac)

    # Ad-hoc workflow add-sign grants ReBAC viewer/approver even without RBAC permission
    await rebac.grant(
        RebacRelationTuple(
            tenant_id="t_group",
            subject="user:u_group_admin",
            relation="approver",
            object_ref="form_record:rec_99",
        )
    )
    decision = await engine.authorize(
        group_ctx,
        permission="forms:record:read",
        granted_permissions=set(),
        object_ref="form_record:rec_99",
        rebac_relation="viewer",
    )
    assert decision == {"allowed": True, "source": "REBAC"}

    # Explicit Deny-First overrides BOTH RBAC and ReBAC
    with pytest.raises(AuthzViolationError) as deny_exc:
        await engine.authorize(
            group_ctx,
            permission="forms:record:read",
            granted_permissions={"forms:record:read"},
            denied_permissions={"forms:record:read"},
            object_ref="form_record:rec_99",
        )
    assert deny_exc.value.code == "EXPLICIT_DENY"

    # Dynamic SoD blocks self-approval
    with pytest.raises(AuthzViolationError) as sod_exc:
        await engine.authorize(
            group_ctx,
            permission="wf:task:approve",
            granted_permissions={"wf:task:approve"},
            record_creator_id="u_group_admin",
            enforce_dynamic_sod=True,
        )
    assert sod_exc.value.code == "DYNAMIC_SOD_VIOLATION"

    # AI Agent OBO tool ceiling enforcement
    ai_ctx = TenantContext(
        user_id="agent_01",
        actor_tenant_id="t_group",
        effective_tenant_id="t_group",
        root_tenant_id="t_group",
        effective_tenant_path="/t_group/",
        db_shard_key="default",
        perm_version=1,
        trace_id=uuid.uuid4().hex,
        actor_type=ActorType.AI_AGENT,
        acting_on_behalf_of="u_group_admin",
        agent_tool_ceiling=["forms.query"],
    )
    with pytest.raises(AuthzViolationError) as ai_exc:
        await engine.authorize(
            ai_ctx,
            permission="forms:record:write",
            granted_permissions={"forms:record:write"},
            tool_name="forms.batch_update",
        )
    assert ai_exc.value.code == "AI_TOOL_CEILING_EXCEEDED"


async def test_base_service_client_propagates_hmac_context_trace_and_retries() -> None:
    secret = "test-internal-hmac-secret-32-bytes!!"
    attempts = {"count": 0}
    stub_app = FastAPI()

    @stub_app.get("/internal/ping")
    async def ping(request: Request, response: Response) -> dict[str, str]:
        attempts["count"] += 1
        if attempts["count"] == 1:
            response.status_code = 503
            return {"status": "transient_error"}
        header = request.headers.get(INTERNAL_CONTEXT_HEADER, "")
        verified = verify_internal_context(header, secret)
        return {"user_id": verified.user_id, "tenant_id": verified.effective_tenant_id}

    client = BaseServiceClient(
        "stub-service",
        "http://stub-service",
        internal_auth_secret=secret,
        max_retries=3,
        transport=httpx.ASGITransport(app=stub_app),
    )
    ctx = TenantContext(
        user_id="u_caller",
        actor_tenant_id="t_alpha",
        effective_tenant_id="t_alpha",
        root_tenant_id="t_alpha",
        effective_tenant_path="/t_alpha/",
        db_shard_key="default",
        perm_version=2,
        trace_id=uuid.uuid4().hex,
    )
    with tenant_context_scope(ctx):
        data = await client.get_json("/internal/ping")
    assert data == {"user_id": "u_caller", "tenant_id": "t_alpha"}
    assert attempts["count"] == 2
    await client.close()
