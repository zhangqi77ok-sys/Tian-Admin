"""P0 regression tests: low-privilege accounts must not escalate via IAM admin endpoints.

Runs with SERVICE_AUTH_REQUIRED=true and JWT/internal secrets aligned between
IAMSettings and the service-auth middleware env, mirroring docker-compose.
"""

from __future__ import annotations

import httpx
import pytest
from iam_service.config import IAMSettings
from iam_service.main import create_app
from iam_service.seed import DEMO_PASSWORD, SUPER_ADMIN_PASSWORD, seed_demo_data
from tian_auth_sdk.events import InMemoryEventBus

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


async def test_low_privilege_user_cannot_escalate(seeded) -> None:
    client, meta = seeded
    officer = await _login(client, "officer_p1", DEMO_PASSWORD)
    plant_1 = meta["tenants"]["plant_1"]["id"]
    group_b = meta["tenants"]["group_b"]["id"]
    director_id = meta["users"]["director_a"]["id"]
    officer_id = meta["users"]["officer_p1"]["id"]
    director_role = meta["roles"]["group_safety_director"]

    attempts = [
        # Create a super-admin account
        client.post(
            "/api/v1/users",
            headers=officer,
            json={
                "tenant_id": plant_1,
                "username": "evil_admin",
                "display_name": "Evil",
                "password": "StrongPassword!123",
                "is_super_admin": True,
            },
        ),
        # Create any account at all
        client.post(
            "/api/v1/users",
            headers=officer,
            json={
                "tenant_id": plant_1,
                "username": "evil_plain",
                "display_name": "Evil",
                "password": "StrongPassword!123",
            },
        ),
        # Promote self / move tenant via update
        client.put(
            f"/api/v1/users/{officer_id}",
            headers=officer,
            json={"is_super_admin": True},
        ),
        # Reset a privileged user's password
        client.post(
            f"/api/v1/users/{director_id}/reset-password",
            headers=officer,
            json={"new_password": "PwnedPassword!123"},
        ),
        # Grant self the group director role (anti-escalation flag off)
        client.put(
            f"/api/v1/users/{officer_id}/roles",
            headers=officer,
            json={"role_ids": [director_role], "enforce_anti_escalation": False},
        ),
        # Mint an API key for another root tenant
        client.post(
            "/api/v1/auth/api-keys",
            headers=officer,
            json={"tenant_id": group_b, "name": "evil", "scopes": ["*"], "actor_type": "SYSTEM"},
        ),
        # Overwrite another user's MFA
        client.post(f"/api/v1/auth/mfa/enroll/{director_id}", headers=officer),
        # Kick a privileged user offline
        client.post(f"/api/v1/auth/kick-out/{director_id}", headers=officer),
    ]
    for coro in attempts:
        r = await coro
        assert r.status_code == 403, f"{r.request.method} {r.request.url.path}: {r.status_code} {r.text}"


async def test_group_admin_scoped_to_own_root_and_cannot_mint_super_admin(seeded) -> None:
    client, meta = seeded
    director = await _login(client, "director_a", DEMO_PASSWORD)
    plant_1 = meta["tenants"]["plant_1"]["id"]
    group_b = meta["tenants"]["group_b"]["id"]
    admin_id = meta["users"]["admin"]["id"]

    # Normal flow: group admin creates a regular user inside own root tenant
    r_ok = await client.post(
        "/api/v1/users",
        headers=director,
        json={
            "tenant_id": plant_1,
            "username": "normal_hire",
            "display_name": "Normal Hire",
            "password": "StrongPassword!123",
        },
    )
    assert r_ok.status_code == 201, r_ok.text
    assert r_ok.json()["is_super_admin"] is False

    # But cannot mint a super admin
    r_sa = await client.post(
        "/api/v1/users",
        headers=director,
        json={
            "tenant_id": plant_1,
            "username": "evil_sa",
            "display_name": "Evil SA",
            "password": "StrongPassword!123",
            "is_super_admin": True,
        },
    )
    assert r_sa.status_code == 403, r_sa.text

    # Nor create users in another root tenant
    r_cross = await client.post(
        "/api/v1/users",
        headers=director,
        json={
            "tenant_id": group_b,
            "username": "cross_hire",
            "display_name": "Cross Hire",
            "password": "StrongPassword!123",
        },
    )
    assert r_cross.status_code == 403, r_cross.text

    # Nor reset the platform super admin's password
    r_reset = await client.post(
        f"/api/v1/users/{admin_id}/reset-password",
        headers=director,
        json={"new_password": "PwnedPassword!123"},
    )
    assert r_reset.status_code == 403, r_reset.text


async def test_platform_super_admin_and_unauthenticated(seeded) -> None:
    client, meta = seeded
    admin = await _login(client, "admin", SUPER_ADMIN_PASSWORD)
    plant_1 = meta["tenants"]["plant_1"]["id"]

    r_ok = await client.post(
        "/api/v1/users",
        headers=admin,
        json={
            "tenant_id": plant_1,
            "username": "by_platform_admin",
            "display_name": "By Platform Admin",
            "password": "StrongPassword!123",
        },
    )
    assert r_ok.status_code == 201, r_ok.text

    r_anon = await client.post(
        "/api/v1/users",
        json={
            "tenant_id": plant_1,
            "username": "anon_hire",
            "display_name": "Anon",
            "password": "StrongPassword!123",
        },
    )
    assert r_anon.status_code == 401, r_anon.text
