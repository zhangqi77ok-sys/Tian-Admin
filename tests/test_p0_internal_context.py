"""P0 回归测试（第十五轮）：内部上下文过期、不下发浏览器、内部端点守卫。

此前签名内部上下文（X-Internal-Context）无 iat/exp、永不过期，且随
登录/刷新/切换租户与 /me/snapshot 响应下发浏览器并存入 sessionStorage；
浏览器只把它用于已不存在的 hazard-service，其余真实服务全走 Bearer。
被窃取或权限已被撤销的旧上下文可无限期冒充身份调用下游服务（中间件
见签名头即跳过 JWT 吊销检查）。同时 /internal/v1/authz/snapshot 与
租户 routing 对任意登录用户开放，可编译任意用户/租户的授权快照、
枚举任意租户分片路由。

修法：签名信封带 iat/exp（默认 300 秒，旧无过期格式一律拒绝）；
浏览器响应不再下发签名上下文；内部端点在鉴权开启时只认签名上下文
且快照请求须与上下文身份一致、routing 须同集团（SYSTEM 除外）。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json

import httpx
import pytest
from iam_service.config import IAMSettings
from iam_service.main import create_app
from iam_service.seed import DEMO_PASSWORD, seed_demo_data
from tian_auth_sdk.context import TenantContext
from tian_auth_sdk.events import InMemoryEventBus
from tian_auth_sdk.token import (
    ContextSignatureError,
    sign_internal_context,
    verify_internal_context,
)

JWT_SECRET = "test-jwt-secret-0123456789abcdef0123456789"
INTERNAL_SECRET = "test-internal-secret-0123456789abcdef01"


def _ctx(**overrides) -> TenantContext:
    base = {
        "user_id": "user-1",
        "actor_tenant_id": "tenant-1",
        "effective_tenant_id": "tenant-1",
        "root_tenant_id": "root-1",
        "effective_tenant_path": "/root-1/tenant-1",
        "db_shard_key": "shard-0",
        "perm_version": 1,
        "trace_id": "trace-1",
    }
    base.update(overrides)
    return TenantContext(**base)


def test_signed_internal_context_expires_and_legacy_format_rejected() -> None:
    ctx = _ctx()
    signed = sign_internal_context(ctx, INTERNAL_SECRET)
    assert verify_internal_context(signed, INTERNAL_SECRET).user_id == "user-1"

    # 已过期信封必须拒绝（ttl 为负模拟签发即过期）
    expired = sign_internal_context(ctx, INTERNAL_SECRET, ttl_seconds=-1)
    with pytest.raises(ContextSignatureError):
        verify_internal_context(expired, INTERNAL_SECRET)

    # 旧格式：裸 TenantContext JSON 签名、无 exp，永不过期，必须拒绝
    payload_b64 = (
        base64.urlsafe_b64encode(ctx.model_dump_json().encode())
        .rstrip(b"=")
        .decode()
    )
    sig = hmac.new(
        INTERNAL_SECRET.encode(), payload_b64.encode(), hashlib.sha256
    ).digest()
    sig_b64 = base64.urlsafe_b64encode(sig).rstrip(b"=").decode()
    with pytest.raises(ContextSignatureError):
        verify_internal_context(f"{payload_b64}.{sig_b64}", INTERNAL_SECRET)

    # 篡改 exp 延长有效期：签名不匹配，必须拒绝
    raw = json.loads(
        base64.urlsafe_b64decode(signed.split(".")[0] + "==").decode()
    )
    raw["exp"] += 10**9
    forged_b64 = (
        base64.urlsafe_b64encode(json.dumps(raw).encode()).rstrip(b"=").decode()
    )
    with pytest.raises(ContextSignatureError):
        verify_internal_context(f"{forged_b64}.{signed.split('.')[1]}", INTERNAL_SECRET)


@pytest.fixture
async def seeded(monkeypatch, tmp_path):
    monkeypatch.setenv("SERVICE_AUTH_REQUIRED", "true")
    monkeypatch.setenv("JWT_SECRET", JWT_SECRET)
    monkeypatch.setenv("INTERNAL_AUTH_SECRET", INTERNAL_SECRET)
    app = create_app(
        database_url=f"sqlite+aiosqlite:///{tmp_path}/iam.db",
        event_bus=InMemoryEventBus(),
        settings=IAMSettings(
            database_url=f"sqlite+aiosqlite:///{tmp_path}/iam.db",
            jwt_secret=JWT_SECRET,
            internal_context_secret=INTERNAL_SECRET,
            blind_index_secret="test-blind-secret-0123456789abcdef0123",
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


async def test_browser_responses_do_not_carry_signed_internal_context(seeded) -> None:
    client, _meta = seeded
    r = await client.post(
        "/api/v1/auth/login",
        json={"username": "officer_p1", "password": DEMO_PASSWORD},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert "signed_internal_context" not in body
    bearer = {"Authorization": f"Bearer {body['access_token']}"}

    r_me = await client.get("/api/v1/me/snapshot", headers=bearer)
    assert r_me.status_code == 200, r_me.text
    me = r_me.json()
    assert "signed_internal_context" not in me
    assert "internal_context_token" not in me
    assert me["snapshot"]["user_id"] == body["user_id"]


async def test_internal_endpoints_require_signed_context_matching_identity(seeded) -> None:
    client, meta = seeded
    group_a = meta["tenants"]["group_a"]["id"]
    group_b = meta["tenants"]["group_b"]["id"]
    director_id = meta["users"]["director_a"]["id"]

    r = await client.post(
        "/api/v1/auth/login",
        json={"username": "officer_p1", "password": DEMO_PASSWORD},
    )
    assert r.status_code == 200, r.text
    login = r.json()
    bearer = {"Authorization": f"Bearer {login['access_token']}"}

    # 浏览器 Bearer 直调内部端点：编译他人快照、读他集团 routing 均拒绝
    r_snap = await client.get(
        "/internal/v1/authz/snapshot",
        headers=bearer,
        params={"user_id": director_id, "target_tenant_id": group_a},
    )
    assert r_snap.status_code == 403, r_snap.text
    r_route = await client.get(
        f"/internal/v1/tenants/{group_b}/routing", headers=bearer
    )
    assert r_route.status_code == 403, r_route.text

    # 服务间签名上下文：只能编译自身快照、读本集团 routing
    ctx = _ctx(
        user_id=login["user_id"],
        actor_tenant_id=login["actor_tenant_id"],
        effective_tenant_id=login["effective_tenant_id"],
        root_tenant_id=login["root_tenant_id"],
        effective_tenant_path=login["effective_tenant_path"],
        db_shard_key=login["db_shard_key"],
        perm_version=login["perm_version"],
    )
    signed = {"X-Internal-Context": sign_internal_context(ctx, INTERNAL_SECRET)}
    r_own = await client.get(
        "/internal/v1/authz/snapshot",
        headers=signed,
        params={
            "user_id": login["user_id"],
            "target_tenant_id": login["effective_tenant_id"],
        },
    )
    assert r_own.status_code == 200, r_own.text
    assert r_own.json()["user_id"] == login["user_id"]

    r_other = await client.get(
        "/internal/v1/authz/snapshot",
        headers=signed,
        params={"user_id": director_id, "target_tenant_id": group_a},
    )
    assert r_other.status_code == 403, r_other.text

    r_own_route = await client.get(
        f"/internal/v1/tenants/{login['effective_tenant_id']}/routing",
        headers=signed,
    )
    assert r_own_route.status_code == 200, r_own_route.text
    r_cross_route = await client.get(
        f"/internal/v1/tenants/{group_b}/routing", headers=signed
    )
    assert r_cross_route.status_code == 403, r_cross_route.text
