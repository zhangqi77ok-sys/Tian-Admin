"""P0 回归测试（第二十轮）：ai-service 身份只认已验证 ctx。

此前 harness 路由在无 ctx 时信任 X-Tenant-Id 头冒充任意集团，
main.py 的旧端点（配额/补全/RAG 入库/MCP 调用/HITL/表单生成）
即使鉴权开启也完全信任请求体 tenant_id、root_tenant_id、
reviewer_id、acting_on_behalf_of：任意低权限登录账号可跨集团
改配额、往他集团知识库投毒、以他集团身份调工具、替他人审批
高危操作（AI 混淆代理人）。

修法：复用 SDK 统一入口 enforce_ctx_identity，鉴权开启时身份
只认中间件注入的签名 ctx，声称值与 ctx 不一致一律 403 并以
ctx 覆盖；harness 无 ctx 且鉴权开启时直接 401，不再信任
X-Tenant-Id。显式关闭鉴权的本地开发保持兼容（存量测试口径）。
"""

from __future__ import annotations

import httpx
import pytest
from ai_service.main import create_ai_app
from fastapi import HTTPException, Request
from tian_auth_sdk.context import ActorType, TenantContext
from tian_auth_sdk.contracts import CompiledAuthzSnapshot
from tian_auth_sdk.token import sign_internal_context
from tian_kernel.messaging import InMemoryEventBroker

INTERNAL_SECRET = "test-internal-secret-for-p0-ai-ctx-32bytes"
JWT_SECRET = "test-jwt-secret-for-p0-ai-ctx-32bytes!!"


def _signed(user_id: str = "u_a", tenant_id: str = "t_a", root: str = "root_a",
            actor_type: ActorType = ActorType.HUMAN) -> dict[str, str]:
    ctx = TenantContext(
        user_id=user_id,
        actor_tenant_id=tenant_id,
        effective_tenant_id=tenant_id,
        root_tenant_id=root,
        effective_tenant_path=f"/{root}/{tenant_id}/",
        db_shard_key="shard_01",
        perm_version=1,
        trace_id="trace-ai-ctx",
        actor_type=actor_type,
    )
    return {"X-Internal-Context": sign_internal_context(ctx, INTERNAL_SECRET)}


class _FakeProvider:
    """模拟 IAM 快照：u_a 持有 forms:record:write（第二十二轮起 MCP 只认快照）。"""

    async def get_snapshot(self, user_id, effective_tenant_id, *, expected_perm_version=None):
        return CompiledAuthzSnapshot(
            user_id=user_id,
            actor_tenant_id=effective_tenant_id,
            root_tenant_id="root_a",
            effective_tenant_id=effective_tenant_id,
            effective_tenant_path="/root_a/t_a/",
            db_shard_key="shard_01",
            perm_version=1,
            action_perms=["forms:record:read", "forms:record:write"],
        )


@pytest.fixture
async def client(monkeypatch):
    monkeypatch.setenv("SERVICE_AUTH_REQUIRED", "true")
    monkeypatch.setenv("JWT_SECRET", JWT_SECRET)
    monkeypatch.setenv("INTERNAL_AUTH_SECRET", INTERNAL_SECRET)
    monkeypatch.delenv("AI_DB_PATH", raising=False)
    app = create_ai_app(
        broker=InMemoryEventBroker(), valkey_url="", snapshot_provider=_FakeProvider()
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://ai"
    ) as cli:
        yield cli


async def test_ai_legacy_endpoints_identity_only_from_ctx(client) -> None:
    hdr = _signed()

    # 跨集团改配额 / 消耗配额 / 表单生成：请求体声称他集团租户必须拒绝
    r = await client.post(
        "/api/v1/ai/quotas", headers=hdr,
        json={"tenant_id": "t_b", "daily_limit": 1, "monthly_limit": 1},
    )
    assert r.status_code == 403, r.text
    r = await client.post(
        "/api/v1/ai/completions", headers=hdr,
        json={"tenant_id": "t_b", "prompt": "hello", "estimated_tokens": 10},
    )
    assert r.status_code == 403, r.text
    r = await client.post(
        "/api/v1/ai/forms/generate", headers=hdr,
        json={"tenant_id": "t_b", "prompt": "费用报销单含金额"},
    )
    assert r.status_code == 403, r.text

    # 本集团正常
    r = await client.post(
        "/api/v1/ai/quotas", headers=hdr,
        json={"tenant_id": "t_a", "daily_limit": 500, "monthly_limit": 5000},
    )
    assert r.status_code == 200, r.text
    r = await client.post(
        "/api/v1/ai/forms/generate", headers=hdr,
        json={"tenant_id": "t_a", "prompt": "费用报销单含金额"},
    )
    assert r.status_code == 200, r.text

    # 跨集团往知识库投毒必须拒绝，本集团入库正常
    r = await client.post(
        "/api/v1/ai/rag/ingest", headers=hdr,
        json={"tenant_id": "t_b", "root_tenant_id": "root_b",
              "source_id": "doc_b", "title": "机密", "content": "独家配方"},
    )
    assert r.status_code == 403, r.text
    r = await client.post(
        "/api/v1/ai/rag/ingest", headers=hdr,
        json={"tenant_id": "t_a", "root_tenant_id": "root_a",
              "source_id": "doc_a", "title": "制度", "content": "报销制度"},
    )
    assert r.status_code == 201, r.text

    # MCP：跨集团调用、冒充他人 acting_on_behalf_of 均须拒绝
    r = await client.post(
        "/api/v1/ai/mcp/invoke", headers=hdr,
        json={"tenant_id": "t_b", "root_tenant_id": "root_b", "agent_id": "bot",
              "acting_on_behalf_of": "u_a",
              "human_permissions": ["forms:record:write"],
              "request": {"tool_name": "forms.batch_update",
                          "arguments": {"record_ids": ["r1"]}}},
    )
    assert r.status_code == 403, r.text
    r = await client.post(
        "/api/v1/ai/mcp/invoke", headers=hdr,
        json={"tenant_id": "t_a", "root_tenant_id": "root_a", "agent_id": "bot",
              "acting_on_behalf_of": "u_boss",
              "human_permissions": ["forms:record:write"],
              "request": {"tool_name": "forms.batch_update",
                          "arguments": {"record_ids": ["r1"]}}},
    )
    assert r.status_code == 403, r.text

    # 本人发起高危工具 -> HITL 票据；冒充他人审批、跨集团读票据均须拒绝
    r = await client.post(
        "/api/v1/ai/mcp/invoke", headers=hdr,
        json={"tenant_id": "t_a", "root_tenant_id": "root_a", "agent_id": "bot",
              "acting_on_behalf_of": "u_a",
              "human_permissions": ["forms:record:write"],
              "request": {"tool_name": "forms.batch_update",
                          "arguments": {"record_ids": ["r1"]}}},
    )
    assert r.status_code == 200, r.text
    ticket_id = r.json()["hitl_ticket_id"]
    assert ticket_id

    r = await client.get("/api/v1/ai/hitl", headers=hdr, params={"tenant_id": "t_b"})
    assert r.status_code == 403, r.text
    r = await client.post(
        f"/api/v1/ai/hitl/{ticket_id}/resolve", headers=hdr,
        json={"tenant_id": "t_a", "reviewer_id": "u_boss", "decision": "APPROVED"},
    )
    assert r.status_code == 403, r.text
    r = await client.post(
        f"/api/v1/ai/hitl/{ticket_id}/resolve", headers=hdr,
        json={"tenant_id": "t_a", "reviewer_id": "u_a", "decision": "APPROVED"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["ticket"]["status"] == "APPROVED"


async def test_ai_system_ctx_can_act_for_any_tenant(client) -> None:
    # SYSTEM 上下文是服务间系统调用，可代任意租户执行（与下游服务口径一致）
    hdr = _signed(user_id="system", tenant_id="platform", root="platform",
                  actor_type=ActorType.SYSTEM)
    r = await client.post(
        "/api/v1/ai/quotas", headers=hdr,
        json={"tenant_id": "t_b", "daily_limit": 500, "monthly_limit": 5000},
    )
    assert r.status_code == 200, r.text


def test_harness_extract_identity_fail_closed_without_ctx(monkeypatch) -> None:
    from ai_service.api.harness_router import _extract_identity

    scope = {
        "type": "http", "method": "GET", "path": "/api/v1/ai/sessions",
        "headers": [(b"x-tenant-id", b"root_b")],
    }
    # 鉴权开启却无已验证 ctx（中间件被绕过/豁免误配）：不得信任 X-Tenant-Id
    monkeypatch.setenv("SERVICE_AUTH_REQUIRED", "true")
    with pytest.raises(HTTPException) as exc:
        _extract_identity(Request(scope))
    assert exc.value.status_code == 401

    # 显式关闭鉴权的本地开发保持兼容
    monkeypatch.setenv("SERVICE_AUTH_REQUIRED", "false")
    uid, tid, root_tid, _, _ = _extract_identity(Request(scope))
    assert (uid, tid, root_tid) == ("anonymous", "root_b", "root_b")
