"""P0 回归测试（第七轮）：表单/流程定义写端点必须有授权守卫。

表单与流程定义决定业务单据结构和审批走向（谁审批、走哪条分支），
低权限安全员与未持有 sys:form:*/sys:wf:* 权限的集团管理员不得
新建/修改/发布/删除定义；平台超管可正常维护，匿名请求一律拒绝。
存储配置与平台配置此前已是平台超管守卫，本轮只处理低代码定义。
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


async def _admin_defs(
    client: httpx.AsyncClient, admin: dict[str, str], tenant_id: str
) -> tuple[str, str]:
    """平台超管预建一个表单定义和一个流程定义，作为越权尝试的目标。"""
    r_form = await client.post(
        "/api/v1/forms/definitions",
        headers=admin,
        json={"tenant_id": tenant_id, "form_key": "p0_guard_form", "title": "守卫测试表单"},
    )
    assert r_form.status_code == 201, r_form.text
    r_wf = await client.post(
        "/api/v1/workflows/definitions",
        headers=admin,
        json={"tenant_id": tenant_id, "wf_key": "p0_guard_wf", "name": "守卫测试流程"},
    )
    assert r_wf.status_code == 201, r_wf.text
    return r_form.json()["id"], r_wf.json()["id"]


async def test_officer_and_director_cannot_write_definitions(seeded) -> None:
    client, meta = seeded
    admin = await _login(client, "admin", SUPER_ADMIN_PASSWORD)
    plant_1 = meta["tenants"]["plant_1"]["id"]
    form_def_id, wf_def_id = await _admin_defs(client, admin, plant_1)

    # officer 无低代码权限；director_a 有多项 iam:*:manage 但不含
    # sys:form:*/sys:wf:*，定义设计权不该随集团管理权自动获得
    for username in ("officer_p1", "director_a"):
        headers = await _login(client, username, DEMO_PASSWORD)
        attempts = [
            client.post(
                "/api/v1/forms/definitions",
                headers=headers,
                json={
                    "tenant_id": plant_1,
                    "form_key": f"evil_{username}",
                    "title": "Evil",
                },
            ),
            client.put(
                f"/api/v1/forms/definitions/{form_def_id}",
                headers=headers,
                json={"title": "Pwned"},
            ),
            client.post(
                f"/api/v1/forms/definitions/{form_def_id}/publish", headers=headers
            ),
            client.delete(f"/api/v1/forms/definitions/{form_def_id}", headers=headers),
            client.post(
                "/api/v1/workflows/definitions",
                headers=headers,
                json={
                    "tenant_id": plant_1,
                    "wf_key": f"evil_{username}",
                    "name": "Evil",
                },
            ),
            client.put(
                f"/api/v1/workflows/definitions/{wf_def_id}",
                headers=headers,
                json={"name": "Pwned"},
            ),
            client.post(
                f"/api/v1/workflows/definitions/{wf_def_id}/publish", headers=headers
            ),
            client.delete(f"/api/v1/workflows/definitions/{wf_def_id}", headers=headers),
        ]
        for coro in attempts:
            r = await coro
            assert r.status_code == 403, (
                f"{username} {r.request.method} {r.request.url.path}: "
                f"{r.status_code} {r.text}"
            )


async def test_platform_admin_can_write_definitions_and_anonymous_rejected(seeded) -> None:
    client, meta = seeded
    admin = await _login(client, "admin", SUPER_ADMIN_PASSWORD)
    plant_1 = meta["tenants"]["plant_1"]["id"]
    form_def_id, wf_def_id = await _admin_defs(client, admin, plant_1)

    r_upd = await client.put(
        f"/api/v1/forms/definitions/{form_def_id}",
        headers=admin,
        json={"title": "改名表单"},
    )
    assert r_upd.status_code == 200, r_upd.text
    r_pub = await client.post(
        f"/api/v1/forms/definitions/{form_def_id}/publish", headers=admin
    )
    assert r_pub.status_code == 200, r_pub.text
    assert r_pub.json()["status"] == "PUBLISHED"

    r_upd_wf = await client.put(
        f"/api/v1/workflows/definitions/{wf_def_id}",
        headers=admin,
        json={"name": "改名流程"},
    )
    assert r_upd_wf.status_code == 200, r_upd_wf.text
    r_pub_wf = await client.post(
        f"/api/v1/workflows/definitions/{wf_def_id}/publish", headers=admin
    )
    assert r_pub_wf.status_code == 200, r_pub_wf.text
    assert r_pub_wf.json()["is_published"] is True

    r_del = await client.delete(
        f"/api/v1/forms/definitions/{form_def_id}", headers=admin
    )
    assert r_del.status_code == 200, r_del.text
    r_del_wf = await client.delete(
        f"/api/v1/workflows/definitions/{wf_def_id}", headers=admin
    )
    assert r_del_wf.status_code == 200, r_del_wf.text

    r_anon = await client.post(
        "/api/v1/forms/definitions",
        json={"tenant_id": plant_1, "form_key": "anon_form", "title": "Anon"},
    )
    assert r_anon.status_code == 401, r_anon.text
    r_anon_wf = await client.post(
        "/api/v1/workflows/definitions",
        json={"tenant_id": plant_1, "wf_key": "anon_wf", "name": "Anon"},
    )
    assert r_anon_wf.status_code == 401, r_anon_wf.text
