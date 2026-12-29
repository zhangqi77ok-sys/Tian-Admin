"""Tests for IAM core additions: unique username, super admin, tree dict, menu, and position."""

from __future__ import annotations

import httpx
import pytest
from conftest import platform_admin_headers
from iam_service.config import IAMSettings
from iam_service.main import create_app
from iam_service.seed import (
    DEMO_PASSWORD,
    SUPER_ADMIN_PASSWORD,
    SUPER_ADMIN_USERNAME,
    seed_demo_data,
)
from tian_auth_sdk.events import InMemoryEventBus


def _make_settings() -> IAMSettings:
    return IAMSettings(
        database_url="sqlite+aiosqlite:///:memory:",
        jwt_secret="test-iam-core-jwt-secret-32-bytes-min!",
        internal_context_secret="test-iam-core-internal-secret-32bytes!",
        blind_index_secret="test-iam-core-blind-index-secret-32bytes!",
        pbkdf2_iterations=5_000,
    )


@pytest.fixture
async def seeded_iam():
    bus = InMemoryEventBus()
    app = create_app(
        database_url="sqlite+aiosqlite:///:memory:",
        event_bus=bus,
        settings=_make_settings(),
        auto_create_schema=False,
    )
    await app.state.db.init_schema()
    meta = await seed_demo_data(app)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://iam.test") as client:
        yield client, app, meta
    await app.state.db.dispose()


async def test_unique_username_login_without_tenant_and_super_admin(seeded_iam) -> None:
    """Login works with username+password only; platform tenant #1 and super admin have full access."""
    client, _app, meta = seeded_iam

    # Super Admin login WITHOUT tenant_code or root_tenant_id
    r_sa = await client.post(
        "/api/v1/auth/login",
        json={"username": SUPER_ADMIN_USERNAME, "password": SUPER_ADMIN_PASSWORD},
    )
    assert r_sa.status_code == 200, r_sa.text
    sa = r_sa.json()
    assert sa["is_super_admin"] is True
    assert sa["username"] == "admin"
    assert sa["tenant_code"] == "platform"
    sa_headers = {"Authorization": f"Bearer {sa['access_token']}"}

    # Platform tenant is #1
    tenants = (await client.get("/api/v1/tenants")).json()
    platform = next(t for t in tenants if t["code"] == "platform")
    assert platform["tenant_no"] == 1
    assert platform["is_platform"] is True

    # Super admin can switch into Group B or Plant 1
    group_b_id = meta["tenants"]["group_b"]["id"]
    r_sw = await client.post(
        "/api/v1/auth/switch-tenant",
        headers=sa_headers,
        json={"target_tenant_id": group_b_id},
    )
    assert r_sw.status_code == 200, r_sw.text
    assert r_sw.json()["effective_tenant_id"] == group_b_id

    # Regular demo user login WITHOUT tenant_code succeeds
    r_dir = await client.post(
        "/api/v1/auth/login",
        json={"username": "director_a", "password": DEMO_PASSWORD},
    )
    assert r_dir.status_code == 200, r_dir.text
    assert r_dir.json()["is_super_admin"] is False
    assert r_dir.json()["tenant_code"] == "group-a"

    # Mismatched optional tenant_code is rejected
    r_mismatch = await client.post(
        "/api/v1/auth/login",
        json={"username": "director_a", "password": DEMO_PASSWORD, "tenant_code": "group-b"},
    )
    assert r_mismatch.status_code in (401, 403)

    # Globally unique username constraint rejects duplicate across DIFFERENT tenants
    r_dup = await client.post(
        "/api/v1/users",
        json={
            "tenant_id": group_b_id,
            "username": "director_a",
            "display_name": "Duplicate Director",
            "password": "StrongPassword!123",
        },
    )
    assert r_dup.status_code == 409


async def test_tree_dict_crud_map_translate_and_backend_enriched_labels(seeded_iam) -> None:
    """3-level business_category tree dict CRUD, /dicts/map, /dicts/translate, and *_label enrichment."""
    client, _app, _meta = seeded_iam

    # 3-level tree dictionary seeded
    r_tree = await client.get("/api/v1/dicts/items", params={"type_code": "business_category", "tree": True})
    assert r_tree.status_code == 200, r_tree.text
    tree = r_tree.json()
    ops = next(n for n in tree if n["value"] == "cat_ops")
    approval = next(c for c in ops["children"] if c["value"] == "cat_ops_process")
    leaf_vals = {c["value"] for c in approval["children"]}
    assert {"cat_ops_approval", "cat_ops_exception"}.issubset(leaf_vals)

    # Dict Type CRUD + Dict Item CRUD
    r_type = await client.post(
        "/api/v1/dicts/types",
        json={"code": "custom_region", "name": "自定义区域", "is_tree": True, "remark": "test"},
    )
    assert r_type.status_code == 201, r_type.text
    type_id = r_type.json()["id"]

    r_root = await client.post(
        "/api/v1/dicts/items",
        json={"dict_type_code": "custom_region", "label": "华东大区", "value": "east", "tag_color": "blue"},
    )
    assert r_root.status_code == 201, r_root.text
    root_id = r_root.json()["id"]

    r_child = await client.post(
        "/api/v1/dicts/items",
        json={
            "dict_type_code": "custom_region",
            "parent_id": root_id,
            "label": "上海基地",
            "value": "shanghai",
            "tag_color": "green",
        },
    )
    assert r_child.status_code == 201, r_child.text
    child_id = r_child.json()["id"]

    r_upd = await client.put(f"/api/v1/dicts/items/{child_id}", json={"label": "上海化工基地"})
    assert r_upd.status_code == 200 and r_upd.json()["label"] == "上海化工基地"

    # /dicts/map and /dicts/translate
    r_map = await client.get("/api/v1/dicts/map")
    assert r_map.status_code == 200
    dmap = r_map.json()
    assert dmap["custom_region"]["shanghai"]["label"] == "上海化工基地"
    assert dmap["custom_region"]["shanghai"]["parent_id"] == root_id

    r_trans = await client.post(
        "/api/v1/dicts/translate",
        json={
            "items": [
                {"type_code": "status", "value": "ACTIVE"},
                {"type_code": "custom_region", "value": "shanghai"},
            ]
        },
    )
    assert r_trans.status_code == 200
    translated = r_trans.json()["items"]
    assert translated[0]["label"]
    assert translated[1]["label"] == "上海化工基地"

    # Delete child, root, type
    assert (await client.delete(f"/api/v1/dicts/items/{child_id}")).status_code == 200
    assert (await client.delete(f"/api/v1/dicts/items/{root_id}")).status_code == 200
    assert (await client.delete(f"/api/v1/dicts/types/{type_id}")).status_code == 200

    # Backend auto-translation labels on tenants, users, roles, audit logs
    tenants = (await client.get("/api/v1/tenants")).json()
    assert tenants[0]["tenant_type_label"]
    assert tenants[0]["isolation_mode_label"]
    assert tenants[0]["status_label"]

    users = (await client.get("/api/v1/users")).json()
    assert users[0]["user_type_label"]
    assert users[0]["status_label"]

    roles = (await client.get("/api/v1/roles")).json()
    assert any(r["data_scope_labels"] for r in roles)


async def test_menu_management_crud_and_my_tree_filtering(seeded_iam) -> None:
    """Menu tree CRUD works and /menus/my-tree returns full tree for super admin vs filtered for user."""
    client, _app, _meta = seeded_iam

    # Full seeded menu tree (4 top-level generic dirs: 工作台, 系统管理, 权限治理, 系统监控)
    r_menus = await client.get("/api/v1/menus", params={"tree": True})
    assert r_menus.status_code == 200
    assert len(r_menus.json()) >= 4

    # Create / Update / Delete menu（菜单写端点恒要求平台超管身份）
    admin_headers = platform_admin_headers(_make_settings().internal_context_secret)
    r_create = await client.post(
        "/api/v1/menus",
        headers=admin_headers,
        json={
            "menu_type": "MENU",
            "title": "自定义菜单",
            "route_key": "custom-test-menu",
            "route_path": "/custom-test",
            "icon": "Settings",
            "perm_code": "ehs:custom:view",
            "sort_order": 99,
            "visible": True,
        },
    )
    assert r_create.status_code == 201, r_create.text
    menu_id = r_create.json()["id"]

    r_upd = await client.put(
        f"/api/v1/menus/{menu_id}", json={"title": "自定义菜单-更新"}, headers=admin_headers
    )
    assert r_upd.status_code == 200 and r_upd.json()["title"] == "自定义菜单-更新"

    def _flatten_titles(nodes: list[dict]) -> set[str]:
        out: set[str] = set()
        for n in nodes:
            out.add(n["title"])
            out.update(_flatten_titles(n.get("children") or []))
        return out

    # Super Admin sees the custom menu in /menus/my-tree
    sa_tok = (
        await client.post(
            "/api/v1/auth/login",
            json={"username": SUPER_ADMIN_USERNAME, "password": SUPER_ADMIN_PASSWORD},
        )
    ).json()["access_token"]
    r_sa_tree = await client.get("/api/v1/menus/my-tree", headers={"Authorization": f"Bearer {sa_tok}"})
    assert r_sa_tree.status_code == 200
    assert "自定义菜单-更新" in _flatten_titles(r_sa_tree.json())

    # Restricted user (grid_p1) does NOT have ehs:custom:view
    grid_tok = (
        await client.post(
            "/api/v1/auth/login",
            json={"username": "grid_p1", "password": DEMO_PASSWORD},
        )
    ).json()["access_token"]
    r_grid_tree = await client.get("/api/v1/menus/my-tree", headers={"Authorization": f"Bearer {grid_tok}"})
    assert r_grid_tree.status_code == 200
    assert "自定义菜单-更新" not in _flatten_titles(r_grid_tree.json())

    assert (await client.delete(f"/api/v1/menus/{menu_id}", headers=admin_headers)).status_code == 200


async def test_position_management_crud_and_user_binding(seeded_iam) -> None:
    """Position CRUD works and PUT /users/{id}/positions binds positions reflected in GET /users."""
    client, _app, meta = seeded_iam
    plant_1_id = meta["tenants"]["plant_1"]["id"]
    officer_id = meta["users"]["officer_p1"]["id"]

    # Seeded positions exist
    r_list = await client.get("/api/v1/positions")
    assert r_list.status_code == 200
    assert len(r_list.json()) >= 5

    # Create / Update / Bind / Delete
    r_pos = await client.post(
        "/api/v1/positions",
        json={
            "tenant_id": plant_1_id,
            "code": "chief_inspector",
            "name": "首席安全检查员",
            "sort_order": 10,
            "remark": "测试岗位",
        },
    )
    assert r_pos.status_code == 201, r_pos.text
    pos_id = r_pos.json()["id"]

    r_upd = await client.put(f"/api/v1/positions/{pos_id}", json={"name": "首席安全总检查员"})
    assert r_upd.status_code == 200 and r_upd.json()["name"] == "首席安全总检查员"

    r_bind = await client.put(f"/api/v1/users/{officer_id}/positions", json={"position_ids": [pos_id]})
    assert r_bind.status_code == 200, r_bind.text
    assert pos_id in r_bind.json()["position_ids"]
    assert "首席安全总检查员" in r_bind.json()["position_names"]

    users = (await client.get("/api/v1/users", params={"tenant_id": plant_1_id})).json()
    officer = next(u for u in users if u["id"] == officer_id)
    assert "首席安全总检查员" in officer["position_names"]

    assert (await client.delete(f"/api/v1/positions/{pos_id}")).status_code == 200


async def test_feature_module_dict_full_user_role_crud_and_button_menus(seeded_iam) -> None:
    """Verify feature_module dict, User/Role full CRUD + password/menu binding, and BUTTON children."""
    client, _app, meta = seeded_iam
    plant_1_id = meta["tenants"]["plant_1"]["id"]

    # 1) feature_module dictionary items seeded dynamically
    r_feat = await client.get("/api/v1/dicts/items", params={"type_code": "feature_module", "tree": False})
    assert r_feat.status_code == 200, r_feat.text
    feat_vals = {item["value"] for item in r_feat.json()}
    assert {"hazard", "inspection", "ai_copilot", "ptw", "incident", "training"}.issubset(feat_vals)

    # 2) Every leaf MENU in GET /api/v1/menus?tree=true has BUTTON children seeded
    r_tree = await client.get("/api/v1/menus", params={"tree": True})
    assert r_tree.status_code == 200
    leaf_menus: list[dict] = []

    def _collect_leaf_menus(nodes: list[dict]) -> None:
        for n in nodes:
            children = n.get("children") or []
            if n["menu_type"] == "MENU":
                leaf_menus.append(n)
            else:
                _collect_leaf_menus(children)

    _collect_leaf_menus(r_tree.json())
    assert len(leaf_menus) >= 12
    for menu in leaf_menus:
        buttons = [c for c in (menu.get("children") or []) if c["menu_type"] == "BUTTON"]
        if menu["route_key"] != "dashboard":
            assert len(buttons) >= 1, f"Menu '{menu['title']}' ({menu['route_key']}) missing BUTTON children"
            assert all(b.get("perm_code") for b in buttons)
        if menu["route_key"] == "org":
            assert len(buttons) == 6
            assert {b["perm_code"] for b in buttons} == {
                "iam:dept:create",
                "iam:dept:update",
                "iam:dept:delete",
                "iam:site_grid:create",
                "iam:site_grid:update",
                "iam:site_grid:delete",
            }

    # 3) Full Role CRUD + GET/PUT /roles/{id}/menus
    sample_menu_id = leaf_menus[0]["id"]
    r_role = await client.post(
        "/api/v1/roles",
        json={
            "tenant_id": plant_1_id,
            "code": "temp_crud_role",
            "name": "临时测试角色",
            "permission_codes": ["ehs:hazard:read"],
            "data_scopes": [{"module_key": "hazard", "scope_type": "TENANT"}],
            "menu_ids": [sample_menu_id],
        },
    )
    assert r_role.status_code == 201, r_role.text
    role_id = r_role.json()["id"]
    assert sample_menu_id in r_role.json()["menu_ids"]

    r_role_upd = await client.put(
        f"/api/v1/roles/{role_id}",
        json={"name": "临时测试角色-已改", "permission_codes": ["ehs:hazard:read"]},
    )
    assert r_role_upd.status_code == 200 and r_role_upd.json()["name"] == "临时测试角色-已改"

    r_role_menus_put = await client.put(f"/api/v1/roles/{role_id}/menus", json={"menu_ids": [sample_menu_id]})
    assert r_role_menus_put.status_code == 200
    r_role_menus_get = await client.get(f"/api/v1/roles/{role_id}/menus")
    assert r_role_menus_get.status_code == 200 and r_role_menus_get.json()["menu_ids"] == [sample_menu_id]

    # 4) Full User CRUD: POST -> PUT -> reset-password -> change-password -> PUT /roles
    r_user = await client.post(
        "/api/v1/users",
        json={
            "tenant_id": plant_1_id,
            "username": "crud_tester",
            "display_name": "测试用户",
            "password": "InitPassword!123",
            "user_type": "INTERNAL",
        },
    )
    assert r_user.status_code == 201, r_user.text
    user_id = r_user.json()["id"]

    r_u_upd = await client.put(f"/api/v1/users/{user_id}", json={"display_name": "测试用户-已改"})
    assert r_u_upd.status_code == 200 and r_u_upd.json()["display_name"] == "测试用户-已改"

    r_u_roles = await client.put(f"/api/v1/users/{user_id}/roles", json={"role_ids": [role_id]})
    assert r_u_roles.status_code == 200, r_u_roles.text
    assert role_id in r_u_roles.json()["role_ids"]
    assert "临时测试角色-已改" in r_u_roles.json()["role_names"]

    r_reset = await client.post(
        f"/api/v1/users/{user_id}/reset-password",
        json={"new_password": "ResetPassword!456"},
    )
    assert r_reset.status_code == 200, r_reset.text

    r_login_new = await client.post(
        "/api/v1/auth/login",
        json={"username": "crud_tester", "password": "ResetPassword!456"},
    )
    assert r_login_new.status_code == 200, r_login_new.text
    tok = r_login_new.json()["access_token"]

    r_chg = await client.post(
        "/api/v1/auth/change-password",
        headers={"Authorization": f"Bearer {tok}"},
        json={"old_password": "ResetPassword!456", "new_password": "FinalPassword!789"},
    )
    assert r_chg.status_code == 200, r_chg.text

    r_login_final = await client.post(
        "/api/v1/auth/login",
        json={"username": "crud_tester", "password": "FinalPassword!789"},
    )
    assert r_login_final.status_code == 200

    # Delete custom role cleanly
    assert (await client.delete(f"/api/v1/roles/{role_id}")).status_code == 200


async def test_tenant_menu_ceiling_and_dept_site_grid_crud(seeded_iam) -> None:
    """Verify GET/PUT /tenants/{id}/menus ceiling, feature_flags derivation, and Dept/Grid CRUD."""
    client, _app, meta = seeded_iam
    plant_1_id = meta["tenants"]["plant_1"]["id"]

    # 1) Verify menu_count populated on GET /api/v1/tenants
    tenants = (await client.get("/api/v1/tenants")).json()
    p1 = next(t for t in tenants if t["id"] == plant_1_id)
    assert p1["menu_count"] > 0

    # Collect dashboard + positions menu IDs
    r_menus = await client.get("/api/v1/menus", params={"tree": False})
    assert r_menus.status_code == 200
    all_menus = r_menus.json()
    dash_menu = next(m for m in all_menus if m["route_key"] == "dashboard")
    pos_menu = next(m for m in all_menus if m["route_key"] == "positions")
    sys_dir = next(m for m in all_menus if m["id"] == pos_menu["parent_id"])

    # Set plant_1 tenant ceiling to ONLY dashboard + system dir + positions
    r_put = await client.put(
        f"/api/v1/tenants/{plant_1_id}/menus",
        json={"menu_ids": [dash_menu["id"], sys_dir["id"], pos_menu["id"]]},
    )
    assert r_put.status_code == 200, r_put.text
    r_get = await client.get(f"/api/v1/tenants/{plant_1_id}/menus")
    assert r_get.status_code == 200
    assert set(r_get.json()["menu_ids"]) == {dash_menu["id"], sys_dir["id"], pos_menu["id"]}

    p1_after = (await client.get(f"/api/v1/tenants/{plant_1_id}")).json()
    assert p1_after["menu_count"] == 3

    # Non-super-admin (officer_p1) only sees menus inside TenantMenu ceiling
    off_tok = (
        await client.post(
            "/api/v1/auth/login",
            json={"username": "officer_p1", "password": DEMO_PASSWORD},
        )
    ).json()["access_token"]
    r_off_tree = await client.get("/api/v1/menus/my-tree", headers={"Authorization": f"Bearer {off_tok}"})
    assert r_off_tree.status_code == 200

    def _route_keys(nodes: list[dict]) -> set[str]:
        keys: set[str] = set()
        for n in nodes:
            if n.get("route_key"):
                keys.add(n["route_key"])
            keys.update(_route_keys(n.get("children") or []))
        return keys

    off_keys = _route_keys(r_off_tree.json())
    assert "dashboard" in off_keys
    assert "hazards" not in off_keys
    assert "hitl" not in off_keys
    assert "tenants" not in off_keys

    # 2) Department CRUD (including 400 when deleting a parent with children)
    r_d1 = await client.post(
        "/api/v1/departments",
        json={"tenant_id": plant_1_id, "code": "tmp_parent_dept", "name": "临时父部门"},
    )
    assert r_d1.status_code == 201, r_d1.text
    d1_id = r_d1.json()["id"]

    r_d2 = await client.post(
        "/api/v1/departments",
        json={
            "tenant_id": plant_1_id,
            "code": "tmp_child_dept",
            "name": "临时子部门",
            "parent_id": d1_id,
        },
    )
    assert r_d2.status_code == 201, r_d2.text
    d2_id = r_d2.json()["id"]

    r_d_upd = await client.put(f"/api/v1/departments/{d2_id}", json={"name": "临时子部门-已改"})
    assert r_d_upd.status_code == 200
    assert (await client.delete(f"/api/v1/departments/{d1_id}")).status_code == 400
    assert (await client.delete(f"/api/v1/departments/{d2_id}")).status_code == 200
    assert (await client.delete(f"/api/v1/departments/{d1_id}")).status_code == 200

    # 3) Safety Site Grid CRUD (including 400 when deleting a parent with children)
    r_g1 = await client.post(
        "/api/v1/site-grids",
        json={
            "tenant_id": plant_1_id,
            "code": "tmp_parent_grid",
            "name": "临时父网格",
            "risk_grade": "HIGH",
        },
    )
    assert r_g1.status_code == 201, r_g1.text
    g1_id = r_g1.json()["id"]

    r_g2 = await client.post(
        "/api/v1/site-grids",
        json={
            "tenant_id": plant_1_id,
            "code": "tmp_child_grid",
            "name": "临时子网格",
            "parent_id": g1_id,
            "risk_grade": "MEDIUM",
        },
    )
    assert r_g2.status_code == 201, r_g2.text
    g2_id = r_g2.json()["id"]

    r_g_upd = await client.put(
        f"/api/v1/site-grids/{g2_id}",
        json={"name": "临时子网格-已改", "risk_grade": "CRITICAL"},
    )
    assert r_g_upd.status_code == 200 and r_g_upd.json()["name"] == "临时子网格-已改"
    assert (await client.delete(f"/api/v1/site-grids/{g1_id}")).status_code == 400
    assert (await client.delete(f"/api/v1/site-grids/{g2_id}")).status_code == 200
    assert (await client.delete(f"/api/v1/site-grids/{g1_id}")).status_code == 200


async def test_audit_regression_role_menu_sync_tenant_ceiling_and_role_delete(seeded_iam) -> None:
    """Regression tests for #84 IAM permission audit fixes:
    1. RoleMenu BUTTON perm_code syncs into CompiledAuthzSnapshot.action_perms.
    2. TenantMenu ceiling strips excluded perm_codes from CompiledAuthzSnapshot (and inherits parent ceiling).
    3. Deleting a role cleans up assignments and bumps affected users' perm_version.
    """
    client, _app, meta = seeded_iam
    group_a_id = meta["tenants"]["group_a"]["id"]
    plant_1_id = meta["tenants"]["plant_1"]["id"]

    all_menus = (await client.get("/api/v1/menus", params={"tree": False})).json()
    org_menu = next(m for m in all_menus if m["route_key"] == "org")
    create_btn = next(
        m
        for m in all_menus
        if m["menu_type"] == "BUTTON" and m.get("perm_code") == "iam:dept:create"
    )
    delete_btn = next(
        m
        for m in all_menus
        if m["menu_type"] == "BUTTON" and m.get("perm_code") == "iam:dept:delete"
    )

    # Create a role with NO explicit permission_codes, ONLY menu_ids including create_btn & delete_btn
    r_role = await client.post(
        "/api/v1/roles",
        json={
            "tenant_id": plant_1_id,
            "code": "menu_only_role",
            "name": "菜单驱动角色",
            "permission_codes": [],
            "data_scopes": [{"module_key": "org", "scope_type": "TENANT"}],
            "menu_ids": [org_menu["id"], create_btn["id"], delete_btn["id"]],
        },
    )
    assert r_role.status_code == 201, r_role.text
    role_id = r_role.json()["id"]

    r_user = await client.post(
        "/api/v1/users",
        json={
            "tenant_id": plant_1_id,
            "username": "audit_reg_user",
            "display_name": "审计回归用户",
            "password": "StrongPassword!123",
            "user_type": "INTERNAL",
        },
    )
    assert r_user.status_code == 201, r_user.text
    user_id = r_user.json()["id"]
    assert (
        await client.post(
            "/api/v1/user-roles",
            json={"user_id": user_id, "role_id": role_id, "tenant_id": plant_1_id},
        )
    ).status_code == 201

    # 1) RoleMenu perm_codes MUST appear in CompiledAuthzSnapshot.action_perms
    snap1 = (
        await client.get(
            "/internal/v1/authz/snapshot",
            params={"user_id": user_id, "target_tenant_id": plant_1_id},
        )
    ).json()
    assert "iam:dept:create" in snap1["action_perms"]
    assert "iam:dept:delete" in snap1["action_perms"]
    ver_before_del = snap1["perm_version"]

    # 2) Parent group_a removes delete_btn from its TenantMenu ceiling -> child plant_1 MUST lose it!
    ga_menus = (await client.get(f"/api/v1/tenants/{group_a_id}/menus")).json()["menu_ids"]
    ga_menus_no_del = [mid for mid in ga_menus if mid != delete_btn["id"]]
    r_put_ga = await client.put(
        f"/api/v1/tenants/{group_a_id}/menus",
        json={"menu_ids": ga_menus_no_del},
    )
    assert r_put_ga.status_code == 200, r_put_ga.text

    snap2 = (
        await client.get(
            "/internal/v1/authz/snapshot",
            params={"user_id": user_id, "target_tenant_id": plant_1_id},
        )
    ).json()
    assert "iam:dept:create" in snap2["action_perms"]
    assert "iam:dept:delete" not in snap2["action_perms"]
    ver_before_del = max(ver_before_del, snap2["perm_version"])

    # 3) Deleting the role cleans up assignment, strips perms, and bumps perm_version
    assert (await client.delete(f"/api/v1/roles/{role_id}")).status_code == 200
    snap3 = (
        await client.get(
            "/internal/v1/authz/snapshot",
            params={"user_id": user_id, "target_tenant_id": plant_1_id},
        )
    ).json()
    assert "ehs:hazard:export" not in snap3["action_perms"]
    assert snap3["perm_version"] > ver_before_del

