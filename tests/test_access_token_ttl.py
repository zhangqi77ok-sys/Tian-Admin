"""Access token lifetime must be one day (86400 seconds)."""

from __future__ import annotations

import httpx
import jwt
import pytest
from iam_service.config import IAMSettings
from iam_service.main import create_app
from tian_auth_sdk.events import InMemoryEventBus
from tian_auth_sdk.token import TokenConfig

ONE_DAY_SECONDS = 86_400


def test_default_access_token_ttl_is_one_day() -> None:
    settings = IAMSettings()
    token_cfg = TokenConfig(secret_key="jwt-secret-key-for-testing-32bytes!")
    assert settings.access_token_ttl_seconds == ONE_DAY_SECONDS
    assert token_cfg.access_token_ttl_seconds == ONE_DAY_SECONDS
    assert settings.refresh_token_ttl_seconds > ONE_DAY_SECONDS


@pytest.fixture
async def iam_client():
    bus = InMemoryEventBus()
    app = create_app(
        database_url="sqlite+aiosqlite:///:memory:",
        event_bus=bus,
        settings=IAMSettings(
            database_url="sqlite+aiosqlite:///:memory:",
            jwt_secret="test-iam-jwt-secret-32-bytes-minimum!",
            internal_context_secret="test-internal-context-secret-32bytes!",
            blind_index_secret="test-blind-index-secret-32bytes!",
            pbkdf2_iterations=5_000,
        ),
        auto_create_schema=False,
    )
    await app.state.db.init_schema()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://iam.test") as client:
        yield client
    await app.state.db.dispose()


async def test_login_and_refresh_issue_one_day_access_tokens(iam_client: httpx.AsyncClient) -> None:
    tenant = (
        await iam_client.post(
            "/api/v1/tenants",
            json={"code": "ttl-grp", "name": "TTL Group", "tenant_type": "GROUP", "db_shard_key": "shard_01"},
        )
    ).json()
    await iam_client.post(
        "/api/v1/users",
        json={
            "tenant_id": tenant["id"],
            "username": "ttl_admin",
            "display_name": "TTL Admin",
            "password": "StrongPassword!123",
            "email": "ttl@example.com",
        },
    )

    login = await iam_client.post(
        "/api/v1/auth/login",
        json={
            "username": "ttl_admin",
            "password": "StrongPassword!123",
            "root_tenant_id": tenant["id"],
        },
    )
    assert login.status_code == 200, login.text
    body = login.json()
    assert body["expires_in"] == ONE_DAY_SECONDS

    claims = jwt.decode(body["access_token"], options={"verify_signature": False})
    assert int(claims["exp"]) - int(claims["iat"]) == ONE_DAY_SECONDS

    tenants = await iam_client.get(
        "/api/v1/auth/tenants",
        headers={"Authorization": f"Bearer {body['access_token']}"},
    )
    assert tenants.status_code == 200, tenants.text

    refreshed = await iam_client.post(
        "/api/v1/auth/refresh",
        json={"refresh_token": body["refresh_token"]},
    )
    assert refreshed.status_code == 200, refreshed.text
    refreshed_body = refreshed.json()
    assert refreshed_body["expires_in"] == ONE_DAY_SECONDS
    refreshed_claims = jwt.decode(refreshed_body["access_token"], options={"verify_signature": False})
    assert int(refreshed_claims["exp"]) - int(refreshed_claims["iat"]) == ONE_DAY_SECONDS
