"""P0 regression tests (round 2): RBAC/tenant/governance admin endpoints need guards.

A low-privilege officer must not create roles, assign roles, create tenants,
weaken SoD/delegation/deny rules, or offboard users. A group admin keeps
working inside their own root tenant and stays locked out of other roots.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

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


async def test_officer_cannot_administer_rbac_tenant_governance(seeded) -> None:
    client, meta = seeded
    officer = await _login(client, "officer_p1", DEMO_PASSWORD)
    plant_1 = meta["tenants"]["plant_1"]["id"]
    group_a = meta["tenants"]["group_a"]["id"]
    officer_id = meta["users"]["officer_p1"]["id"]
    director_id = meta["users"]["director_a"]["id"]
    director_role = meta["roles"]["group_safety_director"]
    officer_role = meta["roles"]["plant_safety_officer"]
    now = datetime.now(UTC)

    attempts = [
        # Create a role carrying every IAM manage permission
        client.post(
            "/api/v1/roles",
            headers=officer,
            json={
                "tenant_id": plant_1,
                "code": "evil_role",
                "name": "Evil",
                "permission_codes": ["iam:user:manage", "iam:role:manage"],
            },
        ),
        # Rewrite own role's permissions
        client.put(
            f"/api/v1/roles/{officer_role}",
            headers=officer,
            json={"permission_codes": ["iam:user:manage"]},
        ),
        # Delete the director role / strip its menus
        client.delete(f"/api/v1/roles/{director_role}", headers=officer),
        client.put(
            f"/api/v1/roles/{director_role}/menus", headers=officer, json={"menu_ids": []}
        ),
        # Direct role assignment bypassing PUT /users/{id}/roles
        client.post(
            "/api/v1/user-roles",
            headers=officer,
            json={
                "user_id": officer_id,
                "role_id": director_role,
                "tenant_id": group_a,
                "enforce_anti_escalation": False,
            },
        ),
        # Create a tenant / flip feature flags / push role templates
        client.post(
            "/api/v1/tenants",
            headers=officer,
            json={"code": "evil-tenant", "name": "Evil", "parent_id": group_a},
        ),
        client.put(
            f"/api/v1/tenants/{plant_1}/feature-flags",
            headers=officer,
            json={"feature_flags": {"ai": True}},
        ),
        client.put(
            f"/api/v1/tenants/{plant_1}/menus", headers=officer, json={"menu_ids": []}
        ),
        # Governance: SoD rule, delegation from director to self, offboard director
        client.post(
            "/api/v1/governance/sod-rules",
            headers=officer,
            json={
                "root_tenant_id": group_a,
                "code": "evil_sod",
                "name": "Evil",
                "rule_type": "STATIC_ROLE",
                "conflict_items": ["a", "b"],
            },
        ),
        client.post(
            "/api/v1/governance/delegations",
            headers=officer,
            json={
                "tenant_id": plant_1,
                "delegator_id": director_id,
                "delegatee_id": officer_id,
                "valid_from": now.isoformat(),
                "valid_until": (now + timedelta(days=30)).isoformat(),
            },
        ),
        client.post(
            f"/api/v1/governance/users/{director_id}/offboard",
            headers=officer,
            json={"reason": "evil"},
        ),
        # Deny rules: create one against the director role
        client.post(
            "/api/v1/governance/deny-rules",
            headers=officer,
            json={
                "tenant_id": plant_1,
                "subject_type": "ROLE",
                "subject_id": director_role,
            },
        ),
        # Permission simulator oracle
        client.post(
            "/api/v1/simulator/evaluate",
            headers=officer,
            json={"user_id": director_id, "target_tenant_id": group_a, "perm_code": "*"},
        ),
    ]
    for coro in attempts:
        r = await coro
        assert r.status_code == 403, (
            f"{r.request.method} {r.request.url.path}: {r.status_code} {r.text}"
        )


async def test_group_admin_works_in_own_root_only(seeded) -> None:
    client, meta = seeded
    director = await _login(client, "director_a", DEMO_PASSWORD)
    plant_1 = meta["tenants"]["plant_1"]["id"]
    group_b = meta["tenants"]["group_b"]["id"]
    admin_id = meta["users"]["admin"]["id"]
    group_b_role = meta["roles"]["group_b_admin"]

    # Normal flow: create a role inside own root
    r_ok = await client.post(
        "/api/v1/roles",
        headers=director,
        json={"tenant_id": plant_1, "code": "plant_auditor", "name": "Plant Auditor"},
    )
    assert r_ok.status_code == 201, r_ok.text

    # Cannot create roles in another root, nor edit/delete that root's roles
    r_cross = await client.post(
        "/api/v1/roles",
        headers=director,
        json={"tenant_id": group_b, "code": "cross_role", "name": "Cross"},
    )
    assert r_cross.status_code == 403, r_cross.text
    r_edit = await client.put(
        f"/api/v1/roles/{group_b_role}", headers=director, json={"name": "Pwned"}
    )
    assert r_edit.status_code == 403, r_edit.text
    r_del = await client.delete(f"/api/v1/roles/{group_b_role}", headers=director)
    assert r_del.status_code == 403, r_del.text

    # Cannot offboard the platform super admin
    r_off = await client.post(
        f"/api/v1/governance/users/{admin_id}/offboard",
        headers=director,
        json={"reason": "evil"},
    )
    assert r_off.status_code == 403, r_off.text


async def test_platform_admin_and_anonymous(seeded) -> None:
    client, meta = seeded
    admin = await _login(client, "admin", SUPER_ADMIN_PASSWORD)
    group_b = meta["tenants"]["group_b"]["id"]

    r_ok = await client.post(
        "/api/v1/roles",
        headers=admin,
        json={"tenant_id": group_b, "code": "platform_made", "name": "Platform Made"},
    )
    assert r_ok.status_code == 201, r_ok.text

    r_anon = await client.post(
        "/api/v1/roles",
        json={"tenant_id": group_b, "code": "anon_role", "name": "Anon"},
    )
    assert r_anon.status_code == 401, r_anon.text
