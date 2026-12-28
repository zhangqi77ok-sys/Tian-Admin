"""P0 回归测试（第十一轮）：审计日志与全链路追踪敏感读端点必须有授权守卫。

审计日志含 before/after 快照，追踪含跨服务调用路径与用户标识，此前
GET /audit/logs、/audit/verify、/traces、/traces/{id} 全无授权守卫且
不做集团过滤：低权限账号可读任意集团审计、枚举全部集团追踪。
修法：审计接 iam:monitor:audit、追踪接 iam:monitor:trace，并锁定本集团。
"""

from __future__ import annotations

import httpx
import pytest
from iam_service.config import IAMSettings
from iam_service.main import create_app
from iam_service.seed import DEMO_PASSWORD, SUPER_ADMIN_PASSWORD, seed_demo_data
from tian_auth_sdk.context import ActorType, TenantContext
from tian_auth_sdk.events import InMemoryEventBus
from tian_auth_sdk.token import sign_internal_context

JWT_SECRET = "p0-test-jwt-secret-32-bytes-minimum!!"
INTERNAL_SECRET = "p0-test-internal-secret-32-bytes-min!"


@pytest.fixture
async def seeded(monkeypatch):
    monkeypatch.setenv("SERVICE_AUTH_REQUIRED", "true")
    monkeypatch.setenv("JWT_SECRET", JWT_SECRET)
    monkeypatch.setenv("INTERNAL_AUTH_SECRET", INTERNAL_SECRET)
    app = create_app(
        database_url="sqlite+aiosqlite:///:memory:",
        event_bus=InMemoryEventBus(),
        settings=IAMSettings(
            database_url="sqlite+aiosqlite:///:memory:",
            jwt_secret=JWT_SECRET,
            internal_context_secret=INTERNAL_SECRET,
            blind_index_secret="p0-test-blind-index-secret-32bytes!",
            pbkdf2_iterations=5_000,
        ),
        auto_create_schema=False,
    )
    await app.state.db.init_schema()
    meta = await seed_demo_data(app)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://iam.test") as client:
        yield client, meta
    await app.state.db.dispose()


async def _login(client: httpx.AsyncClient, username: str, password: str) -> dict[str, str]:
    r = await client.post(
        "/api/v1/auth/login", json={"username": username, "password": password}
    )
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


async def test_audit_reads_require_monitor_permission_and_same_root(seeded) -> None:
    client, meta = seeded
    group_a = meta["tenants"]["group_a"]["id"]
    group_b = meta["tenants"]["group_b"]["id"]

    # officer_p1 无 iam:monitor:audit，连本集团审计也不得读
    officer = await _login(client, "officer_p1", DEMO_PASSWORD)
    for path in ("/api/v1/audit/logs", "/api/v1/audit/verify"):
        r = await client.get(path, headers=officer, params={"tenant_id": group_a})
        assert r.status_code == 403, f"{path}: {r.status_code} {r.text}"

    # director_a 有 iam:monitor:audit：本集团可读，跨集团被拒
    director = await _login(client, "director_a", DEMO_PASSWORD)
    r_ok = await client.get(
        "/api/v1/audit/logs", headers=director, params={"tenant_id": group_a}
    )
    assert r_ok.status_code == 200, r_ok.text
    for path in ("/api/v1/audit/logs", "/api/v1/audit/verify"):
        r = await client.get(path, headers=director, params={"tenant_id": group_b})
        assert r.status_code == 403, f"{path} 跨集团: {r.status_code} {r.text}"

    # 平台超管可读任意集团；匿名拒绝
    admin = await _login(client, "admin", SUPER_ADMIN_PASSWORD)
    r_admin = await client.get(
        "/api/v1/audit/logs", headers=admin, params={"tenant_id": group_b}
    )
    assert r_admin.status_code == 200, r_admin.text
    r_anon = await client.get("/api/v1/audit/logs", params={"tenant_id": group_a})
    assert r_anon.status_code == 401, r_anon.text


async def test_trace_reads_require_monitor_permission_and_same_root(seeded) -> None:
    client, meta = seeded
    group_a = meta["tenants"]["group_a"]["id"]
    group_b = meta["tenants"]["group_b"]["id"]
    admin = await _login(client, "admin", SUPER_ADMIN_PASSWORD)

    # 注入一条集团 B 的追踪 span（服务间 SYSTEM 签名上报通道；
    # 浏览器 Bearer 不得代他集团上报，见 test_p0_trace_ingest）
    trace_b = "p0tracegroupb0000000000000001"
    system_ctx = TenantContext(
        user_id="system",
        actor_tenant_id="platform",
        effective_tenant_id="platform",
        root_tenant_id="platform",
        effective_tenant_path="/platform/",
        db_shard_key="shard_01",
        perm_version=0,
        trace_id=trace_b,
        actor_type=ActorType.SYSTEM,
    )
    r_ingest = await client.post(
        "/internal/v1/traces/spans",
        headers={
            "X-Internal-Context": sign_internal_context(system_ctx, INTERNAL_SECRET)
        },
        json={
            "trace_id": trace_b,
            "span_id": "span-b-1",
            "service_name": "iam-service",
            "operation": "GET /secret",
            "start_time_ms": 1000.0,
            "end_time_ms": 1010.0,
            "duration_ms": 10.0,
            "tenant_id": group_b,
            "root_tenant_id": group_b,
        },
    )
    assert r_ingest.status_code == 200, r_ingest.text

    # officer_p1 有 iam:monitor:trace：列表不得出现集团 B 追踪，
    # 显式查集团 B 被拒，详情不得跨集团读
    officer = await _login(client, "officer_p1", DEMO_PASSWORD)
    r_list = await client.get("/api/v1/traces", headers=officer)
    assert r_list.status_code == 200, r_list.text
    assert all(
        item.get("root_tenant_id") in (None, group_a)
        for item in r_list.json()["items"]
    ), r_list.text
    assert trace_b not in r_list.text
    r_cross = await client.get(
        "/api/v1/traces", headers=officer, params={"tenant_id": group_b}
    )
    assert r_cross.status_code == 403, r_cross.text
    r_detail = await client.get(f"/api/v1/traces/{trace_b}", headers=officer)
    assert r_detail.status_code in (403, 404), r_detail.text

    # 平台超管可读集团 B 追踪详情；匿名拒绝
    r_admin = await client.get(f"/api/v1/traces/{trace_b}", headers=admin)
    assert r_admin.status_code == 200, r_admin.text
    r_anon = await client.get("/api/v1/traces")
    assert r_anon.status_code == 401, r_anon.text
