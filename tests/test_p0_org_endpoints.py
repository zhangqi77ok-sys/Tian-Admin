"""P0 回归测试（第三轮）：组织结构写端点必须有授权守卫。

低权限安全员不得新建/修改/删除部门、安全网格、岗位，不得篡改用户
安全证书（ABAC 资质）或给用户绑定岗位；集团管理员只能在本集团内
操作，跨集团与平台超管目标一律拒绝。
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


async def test_officer_cannot_write_org_structure(seeded) -> None:
    client, meta = seeded
    officer = await _login(client, "officer_p1", DEMO_PASSWORD)
    plant_1 = meta["tenants"]["plant_1"]["id"]
    dept_id = meta["departments"]["p1_ehs"]
    site_id = meta["site_grids"]["p1_tank_zone_a"]
    officer_id = meta["users"]["officer_p1"]["id"]

    attempts = [
        client.post(
            "/api/v1/departments",
            headers=officer,
            json={"tenant_id": plant_1, "code": "evil-dept", "name": "Evil"},
        ),
        client.put(
            f"/api/v1/departments/{dept_id}", headers=officer, json={"name": "Pwned"}
        ),
        client.delete(f"/api/v1/departments/{dept_id}", headers=officer),
        client.post(
            "/api/v1/site-grids",
            headers=officer,
            json={"tenant_id": plant_1, "code": "evil-grid", "name": "Evil"},
        ),
        client.put(
            f"/api/v1/site-grids/{site_id}", headers=officer, json={"name": "Pwned"}
        ),
        client.delete(f"/api/v1/site-grids/{site_id}", headers=officer),
        # 给自己伪造安全证书（ABAC 资质），绕过资质门禁
        client.put(
            f"/api/v1/users/{officer_id}/certs",
            headers=officer,
            json={"abac_certs": {"special_operation": ["hot_work"]}},
        ),
        client.post(
            "/api/v1/positions",
            headers=officer,
            json={"tenant_id": plant_1, "code": "evil-pos", "name": "Evil"},
        ),
        client.put(
            f"/api/v1/users/{officer_id}/positions",
            headers=officer,
            json={"position_ids": []},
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
    gb_dept = meta["departments"]["gb_ehs"]
    gb_site = meta["site_grids"]["gb_workshop"]
    admin_id = meta["users"]["admin"]["id"]
    officer_id = meta["users"]["officer_p1"]["id"]

    # 本集团正常流程：建部门、建岗位、改用户证书
    r_dept = await client.post(
        "/api/v1/departments",
        headers=director,
        json={"tenant_id": plant_1, "code": "new-dept", "name": "新部门"},
    )
    assert r_dept.status_code == 201, r_dept.text
    r_pos = await client.post(
        "/api/v1/positions",
        headers=director,
        json={"tenant_id": plant_1, "code": "new-pos", "name": "新岗位"},
    )
    assert r_pos.status_code == 201, r_pos.text
    r_cert = await client.put(
        f"/api/v1/users/{officer_id}/certs",
        headers=director,
        json={"abac_certs": {"training": ["passed"]}},
    )
    assert r_cert.status_code == 200, r_cert.text

    # 跨集团一律拒绝
    for coro in [
        client.post(
            "/api/v1/departments",
            headers=director,
            json={"tenant_id": group_b, "code": "cross-dept", "name": "Cross"},
        ),
        client.put(
            f"/api/v1/departments/{gb_dept}", headers=director, json={"name": "Pwned"}
        ),
        client.delete(f"/api/v1/departments/{gb_dept}", headers=director),
        client.put(
            f"/api/v1/site-grids/{gb_site}", headers=director, json={"name": "Pwned"}
        ),
        client.delete(f"/api/v1/site-grids/{gb_site}", headers=director),
        client.post(
            "/api/v1/positions",
            headers=director,
            json={"tenant_id": group_b, "code": "cross-pos", "name": "Cross"},
        ),
        # 平台超管的证书/岗位不可被集团管理员篡改
        client.put(
            f"/api/v1/users/{admin_id}/certs",
            headers=director,
            json={"abac_certs": {"x": ["y"]}},
        ),
        client.put(
            f"/api/v1/users/{admin_id}/positions",
            headers=director,
            json={"position_ids": []},
        ),
    ]:
        r = await coro
        assert r.status_code == 403, (
            f"{r.request.method} {r.request.url.path}: {r.status_code} {r.text}"
        )


async def test_platform_admin_and_anonymous(seeded) -> None:
    client, meta = seeded
    admin = await _login(client, "admin", SUPER_ADMIN_PASSWORD)
    group_b = meta["tenants"]["group_b"]["id"]

    r_ok = await client.post(
        "/api/v1/departments",
        headers=admin,
        json={"tenant_id": group_b, "code": "platform-dept", "name": "Platform"},
    )
    assert r_ok.status_code == 201, r_ok.text

    r_anon = await client.post(
        "/api/v1/departments",
        json={"tenant_id": group_b, "code": "anon-dept", "name": "Anon"},
    )
    assert r_anon.status_code == 401, r_anon.text
