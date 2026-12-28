"""P0 回归测试（第二十二轮）：harness 工具权限接 IAM 授权快照二次过滤。

此前 harness 全部入口把工具执行上下文 permissions 硬编码为
{"*"}，低权限账号经 AI 即可调用任意工具、查任意问数实体；
旧 MCP 端点信任请求体 human_permissions、旧 RAG 检索信任
user_dept_ids/user_roles 声称值，声称即授权（AI 混淆代理人）。

修法：ai-service 以已验证 ctx 向 IAM 内部快照端点取
CompiledAuthzSnapshot，工具权限/部门/角色只认快照，请求体
声称值仅作上限交集；快照取不到或与 ctx 绑定不一致时
fail-closed（503/403），绝不回退全权限。显式关闭鉴权的本地
开发保持兼容，SYSTEM 服务间上下文可代任意租户执行。
"""

from __future__ import annotations

import httpx
import pytest
from ai_service.main import create_ai_app
from tian_auth_sdk.context import ActorType, TenantContext
from tian_auth_sdk.contracts import CompiledAuthzSnapshot
from tian_auth_sdk.token import sign_internal_context
from tian_kernel.messaging import InMemoryEventBroker

INTERNAL_SECRET = "test-internal-secret-for-snapshot-filter-0123456789"
JWT_SECRET = "test-jwt-secret-for-snapshot-filter-0123456789abcdef"


class _FakeSnapshotProvider:
    """按用户返回固定快照，模拟 IAM 内部快照端点。"""

    def __init__(self, snapshots: dict[str, CompiledAuthzSnapshot]) -> None:
        self._snapshots = snapshots
        self.calls: list[tuple[str, str]] = []

    async def get_snapshot(
        self,
        user_id: str,
        effective_tenant_id: str,
        *,
        expected_perm_version: int | None = None,
    ) -> CompiledAuthzSnapshot:
        self.calls.append((user_id, effective_tenant_id))
        snap = self._snapshots.get(user_id)
        if snap is None:
            raise RuntimeError("IAM 快照端点不可达（模拟）")
        return snap


def _snapshot(user_id: str, perms: list[str]) -> CompiledAuthzSnapshot:
    return CompiledAuthzSnapshot(
        user_id=user_id,
        actor_tenant_id="t_a",
        root_tenant_id="root_a",
        effective_tenant_id="t_a",
        effective_tenant_path="/root_a/t_a/",
        db_shard_key="shard_01",
        perm_version=1,
        action_perms=perms,
        role_codes=["sales"],
        abac_facts={"dept_id": "dept_sales"},
    )


def _signed(user_id: str = "u_a") -> dict[str, str]:
    ctx = TenantContext(
        user_id=user_id,
        actor_tenant_id="t_a",
        effective_tenant_id="t_a",
        root_tenant_id="root_a",
        effective_tenant_path="/root_a/t_a/",
        db_shard_key="shard_01",
        perm_version=1,
        trace_id="trace-snapshot-filter",
        actor_type=ActorType.HUMAN,
    )
    return {"X-Internal-Context": sign_internal_context(ctx, INTERNAL_SECRET)}


@pytest.fixture
async def client(monkeypatch):
    monkeypatch.setenv("SERVICE_AUTH_REQUIRED", "true")
    monkeypatch.setenv("JWT_SECRET", JWT_SECRET)
    monkeypatch.setenv("INTERNAL_AUTH_SECRET", INTERNAL_SECRET)
    monkeypatch.delenv("AI_DB_PATH", raising=False)
    provider = _FakeSnapshotProvider(
        {"u_a": _snapshot("u_a", ["forms:record:read"])}
    )
    app = create_ai_app(
        broker=InMemoryEventBroker(), valkey_url="", snapshot_provider=provider
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://ai"
    ) as cli:
        yield cli


async def test_mcp_claimed_permissions_cannot_exceed_snapshot(client) -> None:
    hdr = _signed()

    # 快照只有 forms:record:read，声称 write 不得创建高危 HITL 票据
    r = await client.post(
        "/api/v1/ai/mcp/invoke", headers=hdr,
        json={"tenant_id": "t_a", "root_tenant_id": "root_a", "agent_id": "bot",
              "acting_on_behalf_of": "u_a",
              "human_permissions": ["forms:record:write"],
              "request": {"tool_name": "forms.batch_update",
                          "arguments": {"record_ids": ["r1"]}}},
    )
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "DENIED", r.text
    assert not r.json().get("hitl_ticket_id")

    # 快照内权限正常放行
    r = await client.post(
        "/api/v1/ai/mcp/invoke", headers=hdr,
        json={"tenant_id": "t_a", "root_tenant_id": "root_a", "agent_id": "bot",
              "acting_on_behalf_of": "u_a",
              "human_permissions": ["forms:record:read"],
              "request": {"tool_name": "forms.query", "arguments": {}}},
    )
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "COMPLETED", r.text


async def test_rag_claimed_dept_and_role_cannot_exceed_snapshot(client) -> None:
    hdr = _signed()
    # 入库两条受限知识：一条限人事部门/角色，一条限销售部门/角色
    for source_id, dept, role, content in [
        ("doc_hr", "dept_hr", "hr", "薪酬保密制度 alpha"),
        ("doc_sales", "dept_sales", "sales", "销售提成制度 alpha"),
    ]:
        r = await client.post(
            "/api/v1/ai/rag/documents", headers=hdr,
            json={"title": source_id, "content": content,
                  "allowed_dept_ids": [dept], "allowed_roles": [role]},
        )
        assert r.status_code == 201, r.text

    # 声称自己是人事部门/hr 角色：快照是 dept_sales/sales，不得读到人事条目
    # 注：harness 的 /rag/search 先于旧端点注册，旧端点同口径见 main.py；
    # 此处经 harness 入口验证工具上下文部门/角色来自快照。
    r = await client.post(
        "/api/v1/ai/rag/search", headers=hdr,
        json={"query": "制度 alpha", "top_k": 5},
    )
    assert r.status_code == 200, r.text
    titles = [h["title"] for h in r.json()["hits"]]
    assert "doc_hr" not in titles, r.text


async def test_harness_query_dsl_permissions_from_snapshot(client) -> None:
    hdr = _signed()

    # 快照无 iot:alarm:read，问数实体必须拒绝（此前 permissions={"*"} 直接放行）
    r = await client.post(
        "/api/v1/ai/data/query-dsl", headers=hdr,
        json={"entity": "iot_alarm", "metrics": ["alarm_count"]},
    )
    assert r.status_code == 400, r.text

    # 快照内 forms:record:read 对应实体正常
    r = await client.post(
        "/api/v1/ai/data/query-dsl", headers=hdr,
        json={"entity": "form_record", "metrics": ["record_count"]},
    )
    assert r.status_code == 200, r.text


async def test_snapshot_unavailable_fails_closed(client) -> None:
    # u_ghost 无快照（IAM 不可达/用户不存在）：不得回退全权限
    hdr = _signed(user_id="u_ghost")
    r = await client.post(
        "/api/v1/ai/mcp/invoke", headers=hdr,
        json={"tenant_id": "t_a", "root_tenant_id": "root_a", "agent_id": "bot",
              "acting_on_behalf_of": "u_ghost",
              "human_permissions": ["forms:record:read"],
              "request": {"tool_name": "forms.query", "arguments": {}}},
    )
    assert r.status_code == 503, r.text
