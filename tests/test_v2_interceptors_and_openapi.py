"""Tests for kernel interceptors (allowlist, rate limit, body guard, audit) & OpenAPI auth."""

from __future__ import annotations

import time

import httpx
import pytest
from conftest import platform_admin_headers
from fastapi import FastAPI
from iam_service.config import IAMSettings
from iam_service.main import create_app as create_iam_app
from sqlalchemy.ext.asyncio import create_async_engine
from tian_auth_sdk.context import ActorType, get_tenant_context
from tian_kernel.authz import AuthzViolationError
from tian_kernel.interceptors import RouteAllowlist, TenantRateLimiter, install_kernel_interceptors
from tian_kernel.messaging import InMemoryEventBroker
from tian_kernel.openapi_auth import OpenApiAuthError, OpenAppRegistry, compute_openapi_signature


async def test_kernel_interceptors_allowlist_ratelimit_bodyguard_sanitizer_and_audit() -> None:
    app = FastAPI()
    broker = InMemoryEventBroker()
    al = RouteAllowlist(public_paths={"/public/ping"})
    rl = TenantRateLimiter(default_rpm=2)

    install_kernel_interceptors(
        app,
        service_name="test-svc",
        allowlist=al,
        rate_limiter=rl,
        broker=broker,
        enforce_tenant_context=True,
        max_body_bytes=64,
    )

    @app.get("/public/ping")
    async def public_ping() -> dict[str, str]:
        return {"ok": "yes"}

    @app.get("/dynamic/open")
    async def dyn_open() -> dict[str, str]:
        return {"dyn": "ok"}

    @app.post("/api/v1/items")
    async def create_item() -> dict[str, str]:
        ctx = get_tenant_context()
        return {"tenant": ctx.effective_tenant_id if ctx else "none"}

    @app.get("/api/v1/forbidden")
    async def forbidden_route() -> dict[str, str]:
        raise AuthzViolationError("secret role missing", code="ROLE_REQUIRED")

    @app.get("/api/v1/crash")
    async def crash_route() -> dict[str, str]:
        raise RuntimeError("SELECT * FROM secret_password_table failed")

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as cli:
        # 1. Built-in & service allowlist bypass auth
        assert (await cli.get("/public/ping")).status_code == 200
        # 2. Non-public route without context -> 401
        assert (await cli.get("/dynamic/open")).status_code == 401
        # 3. Hot-reload dynamic allowlist opens /dynamic/open immediately without restart!
        al.set_dynamic(paths=["/dynamic/open"])
        assert (await cli.get("/dynamic/open")).status_code == 200

        # 4. Body size guard rejects >64 bytes with 413
        big = await cli.post("/api/v1/items", content=b"x" * 128, headers={"X-Tenant-Id": "t_1"})
        assert big.status_code == 413

        # 5. Tenant rate limiter (default_rpm=2): 2 requests pass, 3rd gets 429 + Retry-After
        r1 = await cli.post(
            "/api/v1/items", json={"a": 1}, headers={"X-Tenant-Id": "t_1", "X-Actor-Id": "u_1"}
        )
        r2 = await cli.post(
            "/api/v1/items", json={"a": 2}, headers={"X-Tenant-Id": "t_1", "X-Actor-Id": "u_1"}
        )
        r3 = await cli.post(
            "/api/v1/items", json={"a": 3}, headers={"X-Tenant-Id": "t_1", "X-Actor-Id": "u_1"}
        )
        assert r1.status_code == 200 and r1.json()["tenant"] == "t_1"
        assert r2.status_code == 200
        assert r3.status_code == 429
        assert "Retry-After" in r3.headers

        # 6. Hot-updating tenant RPM immediately lifts limit
        rl.set_tenant_rpm("t_1", 100)
        assert (await cli.get("/api/v1/forbidden", headers={"X-Tenant-Id": "t_1"})).status_code == 403

        # 7. Exception sanitizer hides internal SQL error on 500
        crash = await cli.get("/api/v1/crash", headers={"X-Tenant-Id": "t_1"})
        assert crash.status_code == 500
        assert "secret_password_table" not in crash.text

        # 8. Automatic write audit recorded POST requests
        assert len(app.state.write_audit_log) >= 2
        assert any(e.subject == "tian.audit.http.write" for e in broker.published)


def test_openapi_ak_sk_hmac_anti_replay_ip_scope_and_oauth2() -> None:
    reg = OpenAppRegistry()
    app, secret = reg.create_app(
        name="ERP Sync",
        tenant_id="t_erp",
        allowed_scopes=["open:forms:write", "open:iot:ingest"],
        ip_whitelist=["10.0.0.5"],
    )
    body = b'{"amount": 100}'
    ts = str(int(time.time()))
    nonce = "nonce-001"
    sig = compute_openapi_signature(
        app_secret=secret, method="POST", path="/open-api/v1/forms", timestamp=ts, nonce=nonce, body=body
    )

    # 1. Valid signed request succeeds & synthesizes SYSTEM TenantContext
    verified_app, ctx = reg.verify_hmac_request(
        app_key=app.app_key,
        timestamp=ts,
        nonce=nonce,
        signature=sig,
        method="POST",
        path="/open-api/v1/forms",
        body=body,
        client_ip="10.0.0.5",
        required_scope="open:forms:write",
    )
    assert verified_app.app_key == app.app_key
    assert ctx.actor_type == ActorType.SYSTEM
    assert ctx.effective_tenant_id == "t_erp"

    # 2. Exact same Nonce replayed -> 401 NONCE_REPLAYED
    with pytest.raises(OpenApiAuthError) as rep_exc:
        reg.verify_hmac_request(
            app_key=app.app_key,
            timestamp=ts,
            nonce=nonce,
            signature=sig,
            method="POST",
            path="/open-api/v1/forms",
            body=body,
            client_ip="10.0.0.5",
        )
    assert rep_exc.value.code == "NONCE_REPLAYED"

    # 3. Tampered body -> 401 INVALID_SIGNATURE
    with pytest.raises(OpenApiAuthError) as sig_exc:
        reg.verify_hmac_request(
            app_key=app.app_key,
            timestamp=ts,
            nonce="nonce-002",
            signature=sig,
            method="POST",
            path="/open-api/v1/forms",
            body=b'{"amount": 99999}',
        )
    assert sig_exc.value.code == "INVALID_SIGNATURE"

    # 4. Disallowed IP -> 403 IP_NOT_ALLOWED
    sig2 = compute_openapi_signature(
        app_secret=secret,
        method="POST",
        path="/open-api/v1/forms",
        timestamp=ts,
        nonce="nonce-003",
        body=body,
    )
    with pytest.raises(OpenApiAuthError) as ip_exc:
        reg.verify_hmac_request(
            app_key=app.app_key,
            timestamp=ts,
            nonce="nonce-003",
            signature=sig2,
            method="POST",
            path="/open-api/v1/forms",
            body=body,
            client_ip="192.168.1.99",
        )
    assert ip_exc.value.code == "IP_NOT_ALLOWED"

    # 5. OAuth2 client_credentials issuance & scope verification
    tok = reg.issue_oauth_token(app_key=app.app_key, app_secret=secret, requested_scopes=["open:forms:write"])
    claims = reg.verify_oauth_token(tok["access_token"], required_scope="open:forms:write")
    assert claims["tenant_id"] == "t_erp"
    with pytest.raises(OpenApiAuthError):
        reg.verify_oauth_token(tok["access_token"], required_scope="open:ai:invoke")


async def test_iam_open_platform_and_security_governance_endpoints() -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    iam_app = create_iam_app(engine=engine, auto_create_schema=True)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=iam_app),
        base_url="http://iam",
        headers=platform_admin_headers(IAMSettings().internal_context_secret),
    ) as cli:
        created = (
            await cli.post(
                "/api/v1/platform/open-apps",
                json={"name": "MES Gateway", "tenant_id": "t_1", "allowed_scopes": ["open:iot:ingest"]},
            )
        ).json()
        ak = created["app"]["app_key"]
        sk = created["app_secret"]
        assert ak.startswith("ak_") and sk.startswith("sk_")

        tok_resp = await cli.post(
            "/api/v1/platform/open-apps/oauth/token",
            json={"app_key": ak, "app_secret": sk, "scopes": ["open:iot:ingest"]},
        )
        assert tok_resp.status_code == 200
        assert tok_resp.json()["token_type"] == "Bearer"

        al = await cli.put(
            "/api/v1/platform/security/allowlist",
            json={"dynamic_paths": ["/api/v1/webhooks/mes"], "dynamic_prefixes": ["/public/"]},
        )
        assert "/api/v1/webhooks/mes" in al.json()["dynamic_paths"]

        rl = await cli.put("/api/v1/platform/security/rate-limits", json={"tenant_id": "t_1", "rpm": 5000})
        assert rl.json()["overrides"]["t_1"] == 5000

    await engine.dispose()
