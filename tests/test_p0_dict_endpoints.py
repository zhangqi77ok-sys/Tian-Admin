"""P0 回归测试（第四轮）：字典写端点必须有授权守卫。

字典是全局数据（状态/类型等标签翻译影响所有租户），低权限安全员与
未持有 iam:dict:* 权限的集团管理员不得新建/修改/删除字典类型与字典项；
平台超管可正常维护，匿名请求一律拒绝。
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


async def _existing_ids(client: httpx.AsyncClient, headers: dict[str, str]) -> tuple[str, str, str]:
    r = await client.get("/api/v1/dicts/types", headers=headers)
    assert r.status_code == 200, r.text
    types = r.json()
    assert types, "种子数据应包含字典类型"
    type_id, type_code = types[0]["id"], types[0]["code"]
    r_items = await client.get(
        "/api/v1/dicts/items", headers=headers, params={"type_code": type_code}
    )
    assert r_items.status_code == 200, r_items.text
    items = r_items.json()
    assert items, "种子字典类型应包含字典项"
    return type_id, type_code, items[0]["id"]


async def test_officer_and_director_cannot_write_dicts(seeded) -> None:
    client, _meta = seeded
    admin = await _login(client, "admin", SUPER_ADMIN_PASSWORD)
    type_id, type_code, item_id = await _existing_ids(client, admin)

    # officer 无任何字典权限；director_a 有多项 iam:*:manage 但不含
    # iam:dict:manage，全局字典不该被集团管理员篡改
    for username in ("officer_p1", "director_a"):
        headers = await _login(client, username, DEMO_PASSWORD)
        attempts = [
            client.post(
                "/api/v1/dicts/types",
                headers=headers,
                json={"code": f"evil_{username}", "name": "Evil"},
            ),
            client.put(
                f"/api/v1/dicts/types/{type_id}",
                headers=headers,
                json={"name": "Pwned"},
            ),
            client.delete(f"/api/v1/dicts/types/{type_id}", headers=headers),
            client.post(
                "/api/v1/dicts/items",
                headers=headers,
                json={
                    "dict_type_code": type_code,
                    "label": "Evil",
                    "value": f"EVIL_{username}",
                },
            ),
            client.put(
                f"/api/v1/dicts/items/{item_id}",
                headers=headers,
                json={"label": "Pwned"},
            ),
            client.delete(f"/api/v1/dicts/items/{item_id}", headers=headers),
        ]
        for coro in attempts:
            r = await coro
            assert r.status_code == 403, (
                f"{username} {r.request.method} {r.request.url.path}: "
                f"{r.status_code} {r.text}"
            )


async def test_platform_admin_can_write_dicts_and_anonymous_rejected(seeded) -> None:
    client, _meta = seeded
    admin = await _login(client, "admin", SUPER_ADMIN_PASSWORD)

    r_type = await client.post(
        "/api/v1/dicts/types",
        headers=admin,
        json={"code": "p0_test_dict", "name": "P0 测试字典"},
    )
    assert r_type.status_code == 201, r_type.text
    type_id = r_type.json()["id"]

    r_item = await client.post(
        "/api/v1/dicts/items",
        headers=admin,
        json={"dict_type_code": "p0_test_dict", "label": "甲", "value": "A"},
    )
    assert r_item.status_code == 201, r_item.text
    item_id = r_item.json()["id"]

    r_upd = await client.put(
        f"/api/v1/dicts/items/{item_id}", headers=admin, json={"label": "乙"}
    )
    assert r_upd.status_code == 200, r_upd.text
    r_upd_type = await client.put(
        f"/api/v1/dicts/types/{type_id}", headers=admin, json={"name": "改名"}
    )
    assert r_upd_type.status_code == 200, r_upd_type.text

    r_del_item = await client.delete(f"/api/v1/dicts/items/{item_id}", headers=admin)
    assert r_del_item.status_code == 200, r_del_item.text
    r_del_type = await client.delete(f"/api/v1/dicts/types/{type_id}", headers=admin)
    assert r_del_type.status_code == 200, r_del_type.text

    r_anon = await client.post(
        "/api/v1/dicts/types", json={"code": "anon_dict", "name": "Anon"}
    )
    assert r_anon.status_code == 401, r_anon.text
