"""P0 回归测试（第十三轮）：其余敏感读端点守卫与跨集团锁定。

此前治理（SoD/代理/deny-rule）、角色详情/菜单、权限目录、租户菜单/
后代/drilldown、部门/网格/岗位、表单/流程定义列表、auth/tenants、
文件内容下载等读端点不校验 ctx 或信任查询参数：低权限账号可跨集团
枚举组织与权限结构、读治理规则、冒充他人查可访问租户、无签名下载
任意文件。修法分三档：治理与管理目录读接权限码 + 同集团；组织结构
与定义列表（前端选择器共用）接登录校验 + 同集团锁定；文件内容改
短期签名 URL（保 <img> 预览）或同集团登录态。
"""

from __future__ import annotations

import httpx
import pytest
from iam_service.config import IAMSettings
from iam_service.main import create_app
from iam_service.models.storage import StorageConfig, StoredFile
from iam_service.seed import DEMO_PASSWORD, SUPER_ADMIN_PASSWORD, seed_demo_data
from tian_auth_sdk.events import InMemoryEventBus
from tian_auth_sdk.rls import system_bypass_scope

JWT_SECRET = "p0-test-jwt-secret-32-bytes-minimum!!"
INTERNAL_SECRET = "p0-test-internal-secret-32-bytes-min!"


@pytest.fixture
async def seeded(monkeypatch, tmp_path):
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
    # 注入一个集团 A 的本地文件，验证文件内容下载守卫
    group_a = meta["tenants"]["group_a"]["id"]
    obj = tmp_path / "secret.txt"
    obj.write_bytes(b"group-a-secret")
    # 测试直连注入数据是系统路径，显式 bypass（RLS fail-closed）
    with system_bypass_scope():
        async with app.state.db.session_factory() as session:
            cfg = StorageConfig(
                code="test-local",
                name="测试本地存储",
                provider_type="LOCAL",
                base_prefix="uploads",
                config_json={"local_root": str(tmp_path)},
                is_default=False,
                is_enabled=True,
            )
            session.add(cfg)
            await session.flush()
            rec = StoredFile(
                tenant_id=group_a,
                root_tenant_id=group_a,
                storage_config_id=cfg.id,
                provider_type="LOCAL",
                bucket="",
                object_key="secret.txt",
                biz_type="GENERAL",
                original_name="secret.txt",
                content_type="text/plain",
                size_bytes=14,
                sha256="0" * 64,
                uploaded_by=meta["users"]["officer_p1"]["id"],
            )
            session.add(rec)
            await session.commit()
            meta["file_id"] = rec.id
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


async def test_governance_reads_require_permission_and_same_root(seeded) -> None:
    client, meta = seeded
    group_a = meta["tenants"]["group_a"]["id"]
    group_b = meta["tenants"]["group_b"]["id"]

    # officer 无 iam:governance:manage：本集团治理读也拒绝
    officer = await _login(client, "officer_p1", DEMO_PASSWORD)
    for path, params in (
        ("/api/v1/governance/sod-rules", {"root_tenant_id": group_a}),
        ("/api/v1/governance/delegations", {}),
        ("/api/v1/governance/deny-rules", {}),
    ):
        r = await client.get(path, headers=officer, params=params)
        assert r.status_code == 403, f"{path}: {r.status_code} {r.text}"

    # director 有治理权限：本集团可读，跨集团拒绝
    director = await _login(client, "director_a", DEMO_PASSWORD)
    r_ok = await client.get(
        "/api/v1/governance/sod-rules", headers=director, params={"root_tenant_id": group_a}
    )
    assert r_ok.status_code == 200 and r_ok.json(), r_ok.text
    for path, params in (
        ("/api/v1/governance/sod-rules", {"root_tenant_id": group_b}),
        ("/api/v1/governance/delegations", {"root_tenant_id": group_b}),
        ("/api/v1/governance/deny-rules", {"tenant_id": group_b}),
    ):
        r = await client.get(path, headers=director, params=params)
        assert r.status_code == 403, f"{path} 跨集团: {r.status_code} {r.text}"
    r_list = await client.get("/api/v1/governance/deny-rules", headers=director)
    assert r_list.status_code == 200, r_list.text
    assert all(row["root_tenant_id"] == group_a for row in r_list.json())


async def test_admin_catalog_reads_require_permission_and_same_root(seeded) -> None:
    client, meta = seeded
    group_a = meta["tenants"]["group_a"]["id"]
    group_b = meta["tenants"]["group_b"]["id"]
    director_role = meta["roles"]["group_safety_director"]
    group_b_role = meta["roles"]["group_b_admin"]

    officer = await _login(client, "officer_p1", DEMO_PASSWORD)
    for path in (
        f"/api/v1/roles/{director_role}",
        f"/api/v1/roles/{director_role}/menus",
        "/api/v1/permissions",
        f"/api/v1/tenants/{group_a}/menus",
        f"/api/v1/tenants/{group_a}/descendants",
    ):
        r = await client.get(path, headers=officer)
        assert r.status_code == 403, f"{path}: {r.status_code} {r.text}"

    director = await _login(client, "director_a", DEMO_PASSWORD)
    for path in (
        f"/api/v1/roles/{director_role}",
        f"/api/v1/roles/{director_role}/menus",
        "/api/v1/permissions",
        f"/api/v1/tenants/{group_a}/menus",
        f"/api/v1/tenants/{group_a}/descendants",
    ):
        r = await client.get(path, headers=director)
        assert r.status_code == 200, f"{path}: {r.status_code} {r.text}"
    for path in (
        f"/api/v1/roles/{group_b_role}",
        f"/api/v1/roles/{group_b_role}/menus",
        f"/api/v1/tenants/{group_b}/menus",
        f"/api/v1/tenants/{group_b}/descendants",
    ):
        r = await client.get(path, headers=director)
        assert r.status_code == 403, f"{path} 跨集团: {r.status_code} {r.text}"

    # drilldown 不得信任查询参数伪造 actor：officer 伪造集团 B 身份探测集团 B
    r_forge = await client.get(
        f"/api/v1/tenants/{group_b}/drilldown-check",
        headers=officer,
        params={
            "actor_root_tenant_id": group_b,
            "actor_scope_path": f"/{group_b}",
        },
    )
    assert r_forge.status_code == 403, r_forge.text
    # director 用自身真实参数校验本集团子租户可达
    plant_1 = meta["tenants"]["plant_1"]["id"]
    login = await client.post(
        "/api/v1/auth/login", json={"username": "director_a", "password": DEMO_PASSWORD}
    )
    r_ok = await client.get(
        f"/api/v1/tenants/{plant_1}/drilldown-check",
        headers=director,
        params={
            "actor_root_tenant_id": group_a,
            "actor_scope_path": login.json()["effective_tenant_path"],
        },
    )
    assert r_ok.status_code == 200, r_ok.text


async def test_org_and_definition_reads_locked_to_own_root(seeded) -> None:
    client, meta = seeded
    group_a = meta["tenants"]["group_a"]["id"]
    group_b = meta["tenants"]["group_b"]["id"]
    plant_1 = meta["tenants"]["plant_1"]["id"]
    officer = await _login(client, "officer_p1", DEMO_PASSWORD)

    # 组织结构：本集团可读（前端选择器），跨集团拒绝
    r_ok = await client.get(
        "/api/v1/departments", headers=officer, params={"tenant_id": plant_1}
    )
    assert r_ok.status_code == 200, r_ok.text
    for path, params in (
        ("/api/v1/departments", {"tenant_id": group_b}),
        ("/api/v1/site-grids", {"tenant_id": group_b}),
        ("/api/v1/positions", {"root_tenant_id": group_b}),
        ("/api/v1/positions", {"tenant_id": group_b}),
        ("/api/v1/forms/definitions", {"tenant_id": group_b}),
        ("/api/v1/workflows/definitions", {"tenant_id": group_b}),
    ):
        r = await client.get(path, headers=officer, params=params)
        assert r.status_code == 403, f"{path} {params}: {r.status_code} {r.text}"

    # 不带参数的列表只返回本集团数据
    for path in ("/api/v1/positions", "/api/v1/forms/definitions", "/api/v1/workflows/definitions"):
        r = await client.get(path, headers=officer)
        assert r.status_code == 200, f"{path}: {r.status_code} {r.text}"
        assert all(row["root_tenant_id"] == group_a for row in r.json()), path

    # auth/tenants 只能查本人（或平台/用户管理员），不得枚举他人
    director_id = meta["users"]["director_a"]["id"]
    r_other = await client.get(
        "/api/v1/auth/tenants", headers=officer, params={"user_id": director_id}
    )
    assert r_other.status_code == 403, r_other.text
    r_self = await client.get("/api/v1/auth/tenants", headers=officer)
    assert r_self.status_code == 200 and r_self.json(), r_self.text


async def test_file_content_requires_signed_url_or_same_root_login(seeded) -> None:
    client, meta = seeded
    file_id = meta["file_id"]

    # 匿名无签名不得下载
    r_anon = await client.get(f"/api/v1/files/{file_id}/content")
    assert r_anon.status_code == 401, r_anon.text

    # 跨集团登录态无签名不得下载
    admin_b = await _login(client, "admin_b", DEMO_PASSWORD)
    r_cross = await client.get(f"/api/v1/files/{file_id}/content", headers=admin_b)
    assert r_cross.status_code == 403, r_cross.text

    # 本集团登录态可下载；文件列表返回的签名 URL 无登录态也可下载（<img> 预览）
    officer = await _login(client, "officer_p1", DEMO_PASSWORD)
    r_ok = await client.get(f"/api/v1/files/{file_id}/content", headers=officer)
    assert r_ok.status_code == 200 and r_ok.content == b"group-a-secret", r_ok.text
    r_list = await client.get("/api/v1/files", headers=officer)
    assert r_list.status_code == 200, r_list.text
    url = next(row["url"] for row in r_list.json() if row["id"] == file_id)
    assert "token=" in url, url
    signed_path = url.removeprefix("/iam-api")
    r_signed = await client.get(signed_path)
    assert r_signed.status_code == 200 and r_signed.content == b"group-a-secret", r_signed.text

    # 平台超管可下载任意集团文件
    admin = await _login(client, "admin", SUPER_ADMIN_PASSWORD)
    r_admin = await client.get(f"/api/v1/files/{file_id}/content", headers=admin)
    assert r_admin.status_code == 200, r_admin.text
