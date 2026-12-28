"""P0 回归测试（第二十一轮）：span 上报端点不得信任请求体身份。

此前 POST /internal/v1/traces/spans 只靠中间件验已登录，handler
完全信任请求体 tenant_id/root_tenant_id/user_id/service_name：
任意低权限账号可把伪造 span 写进其他集团的追踪、冒充服务端
span、覆盖同 trace 已有 span（去重替换），污染审计追踪证据；
批量与单条体积无上限还可撑爆内存追踪库。

修法：签名 SYSTEM 上下文（服务间上报）可代任意租户；其余
调用方声称的租户/集团/用户与已验证 ctx 不一致一律 403，
缺失字段以 ctx 填充；浏览器 Bearer 上报强制标为 frontend
CLIENT span；禁止覆盖他人或服务端的已有 span；批量与单条
体积设上限。显式关闭鉴权的本地开发保持兼容。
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

JWT_SECRET = "test-jwt-secret-for-p0-trace-ingest-0123456789"
INTERNAL_SECRET = "test-internal-secret-for-p0-trace-ingest-0123456789"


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
            blind_index_secret="test-blind-index-secret-0123456789",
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


async def _login(client: httpx.AsyncClient, username: str, password: str) -> dict:
    r = await client.post(
        "/api/v1/auth/login", json={"username": username, "password": password}
    )
    assert r.status_code == 200, r.text
    body = r.json()
    body["_headers"] = {"Authorization": f"Bearer {body['access_token']}"}
    return body


def _signed(
    *,
    user_id: str,
    tenant_id: str,
    root: str,
    actor_type: ActorType = ActorType.HUMAN,
) -> dict[str, str]:
    ctx = TenantContext(
        user_id=user_id,
        actor_tenant_id=tenant_id,
        effective_tenant_id=tenant_id,
        root_tenant_id=root,
        effective_tenant_path=f"/{root}/{tenant_id}/",
        db_shard_key="shard_01",
        perm_version=1,
        trace_id="trace-ingest-test",
        actor_type=actor_type,
    )
    return {"X-Internal-Context": sign_internal_context(ctx, INTERNAL_SECRET)}


def _span(trace_id: str, span_id: str, **overrides) -> dict:
    span = {
        "trace_id": trace_id,
        "span_id": span_id,
        "service_name": "frontend",
        "operation": "GET /api/v1/users",
        "kind": "CLIENT",
        "start_time_ms": 1000.0,
        "end_time_ms": 1010.0,
        "duration_ms": 10.0,
    }
    span.update(overrides)
    return span


async def test_bearer_cannot_forge_other_group_or_user_span(seeded) -> None:
    client, meta = seeded
    group_b = meta["tenants"]["group_b"]["id"]
    director_id = meta["users"]["director_a"]["id"]
    officer = await _login(client, "officer_p1", DEMO_PASSWORD)

    # 冒充集团 B + 他人 + 服务端 span：必须拒绝
    r = await client.post(
        "/internal/v1/traces/spans",
        headers=officer["_headers"],
        json=_span(
            "forgedtrace00000000000000000001",
            "span-forged-1",
            service_name="iam-service",
            kind="SERVER",
            tenant_id=group_b,
            root_tenant_id=group_b,
            user_id=director_id,
        ),
    )
    assert r.status_code == 403, r.text

    # 只冒充他人 user_id（本集团）同样拒绝
    r = await client.post(
        "/internal/v1/traces/spans",
        headers=officer["_headers"],
        json=_span(
            "forgedtrace00000000000000000002",
            "span-forged-2",
            tenant_id=officer["effective_tenant_id"],
            root_tenant_id=officer["root_tenant_id"],
            user_id=director_id,
        ),
    )
    assert r.status_code == 403, r.text

    # 匿名上报拒绝
    r = await client.post(
        "/internal/v1/traces/spans",
        json=_span("forgedtrace00000000000000000003", "span-forged-3"),
    )
    assert r.status_code == 401, r.text


async def test_bearer_frontend_span_bound_to_ctx_and_cannot_overwrite_server_span(
    seeded,
) -> None:
    client, meta = seeded
    group_a = meta["tenants"]["group_a"]["id"]
    officer = await _login(client, "officer_p1", DEMO_PASSWORD)
    admin = await _login(client, "admin", SUPER_ADMIN_PASSWORD)

    # 服务端先以 SYSTEM 签名上下文上报一条服务端 span
    trace_id = "servertrace000000000000000000001"
    system = _signed(
        user_id="system",
        tenant_id="platform",
        root="platform",
        actor_type=ActorType.SYSTEM,
    )
    r = await client.post(
        "/internal/v1/traces/spans",
        headers=system,
        json=_span(
            trace_id,
            "span-server-1",
            service_name="iam-service",
            kind="SERVER",
            operation="GET /api/v1/users",
            tenant_id=officer["effective_tenant_id"],
            root_tenant_id=group_a,
            user_id=officer["user_id"],
        ),
    )
    assert r.status_code == 200, r.text

    # 浏览器试图覆盖同一 span_id 篡改服务端证据：拒绝
    r = await client.post(
        "/internal/v1/traces/spans",
        headers=officer["_headers"],
        json=_span(
            trace_id,
            "span-server-1",
            operation="GET /forged",
            tenant_id=officer["effective_tenant_id"],
            root_tenant_id=officer["root_tenant_id"],
            user_id=officer["user_id"],
        ),
    )
    assert r.status_code == 403, r.text

    # 合法前端 span：身份与 ctx 一致，即使声称服务端名也被强制标为 frontend
    r = await client.post(
        "/internal/v1/traces/spans",
        headers=officer["_headers"],
        json=_span(
            trace_id,
            "span-frontend-1",
            service_name="iam-service",
            kind="SERVER",
            tenant_id=officer["effective_tenant_id"],
            root_tenant_id=officer["root_tenant_id"],
            user_id=officer["user_id"],
        ),
    )
    assert r.status_code == 200, r.text

    r = await client.get(f"/api/v1/traces/{trace_id}", headers=admin["_headers"])
    assert r.status_code == 200, r.text
    spans = {s["span_id"]: s for s in r.json()["spans"]}
    assert spans["span-server-1"]["service_name"] == "iam-service"
    assert spans["span-server-1"]["operation"] == "GET /api/v1/users"
    assert spans["span-frontend-1"]["service_name"] == "frontend"
    assert spans["span-frontend-1"]["kind"] == "CLIENT"
    assert spans["span-frontend-1"]["user_id"] == officer["user_id"]
    assert spans["span-frontend-1"]["root_tenant_id"] == group_a


async def test_signed_non_system_bound_and_batch_capped(seeded) -> None:
    client, meta = seeded
    group_a = meta["tenants"]["group_a"]["id"]
    group_b = meta["tenants"]["group_b"]["id"]
    officer = await _login(client, "officer_p1", DEMO_PASSWORD)

    # 非 SYSTEM 签名上下文声称他集团：拒绝
    signed_a = _signed(
        user_id=officer["user_id"],
        tenant_id=officer["effective_tenant_id"],
        root=group_a,
    )
    r = await client.post(
        "/internal/v1/traces/spans",
        headers=signed_a,
        json=_span(
            "signedtrace000000000000000000001",
            "span-signed-1",
            service_name="form-service",
            kind="SERVER",
            tenant_id=group_b,
            root_tenant_id=group_b,
            user_id=officer["user_id"],
        ),
    )
    assert r.status_code == 403, r.text

    # 本集团服务端 span 正常（签名通道保留服务名）
    r = await client.post(
        "/internal/v1/traces/spans",
        headers=signed_a,
        json=_span(
            "signedtrace000000000000000000001",
            "span-signed-1",
            service_name="form-service",
            kind="SERVER",
            tenant_id=officer["effective_tenant_id"],
            root_tenant_id=group_a,
            user_id=officer["user_id"],
        ),
    )
    assert r.status_code == 200, r.text

    # 超大批量拒绝，防止撑爆内存追踪库
    big = [
        _span(
            f"bulktrace{i:024d}",
            f"span-bulk-{i}",
            tenant_id=officer["effective_tenant_id"],
            root_tenant_id=officer["root_tenant_id"],
            user_id=officer["user_id"],
        )
        for i in range(129)
    ]
    r = await client.post(
        "/internal/v1/traces/spans", headers=officer["_headers"], json={"spans": big}
    )
    assert r.status_code == 422, r.text


def test_http_exporter_signs_system_context_per_batch() -> None:
    """服务间上报通道：导出器须逐批现签 SYSTEM 上下文，不能裸发。"""
    from tian_auth_sdk.telemetry import HttpTraceExporter, SpanRecord
    from tian_auth_sdk.token import verify_internal_context

    captured: dict = {}

    class _StubOpener:
        def open(self, req, timeout=None):
            captured["headers"] = dict(req.header_items())
            return object()

    exporter = HttpTraceExporter(
        "http://iam.test/internal/v1/traces/spans",
        internal_context_secret=INTERNAL_SECRET,
    )
    try:
        exporter._opener = _StubOpener()  # type: ignore[assignment]
        exporter._send_batch(
            [
                SpanRecord(
                    trace_id="exportertrace0000000000000000001",
                    span_id="span-exporter-1",
                    service_name="form-service",
                    operation="POST /forms",
                    start_time_ms=1000.0,
                    end_time_ms=1010.0,
                    duration_ms=10.0,
                )
            ]
        )
    finally:
        exporter.close()

    signed = captured["headers"].get("X-internal-context")
    assert signed, captured
    ctx = verify_internal_context(signed, INTERNAL_SECRET)
    assert ctx.actor_type == ActorType.SYSTEM
