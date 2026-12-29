"""Comprehensive test suite for iam-service: hierarchy, auth, governance, RBAC snapshot, simulator, audit."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx
import pyotp
import pytest
from conftest import platform_admin_headers
from iam_service.config import IAMSettings
from iam_service.main import create_app
from iam_service.models.audit import AuditLog
from sqlalchemy import update
from tian_auth_sdk.contracts import DataScopeType, FieldVisibility
from tian_auth_sdk.events import InMemoryEventBus


def _make_iam_settings() -> IAMSettings:
    return IAMSettings(
        database_url="sqlite+aiosqlite:///:memory:",
        jwt_secret="test-iam-jwt-secret-32-bytes-minimum!",
        internal_context_secret="test-internal-context-secret-32bytes!",
        blind_index_secret="test-blind-index-secret-32bytes!",
        pbkdf2_iterations=5_000,  # fast for unit tests while using real PBKDF2-HMAC-SHA256
    )


@pytest.fixture
async def iam_env():
    bus = InMemoryEventBus()
    app = create_app(
        database_url="sqlite+aiosqlite:///:memory:",
        event_bus=bus,
        settings=_make_iam_settings(),
        auto_create_schema=False,
    )
    await app.state.db.init_schema()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://iam.test") as client:
        yield client, app, bus
    await app.state.db.dispose()


async def test_tenant_hierarchy_shard_inheritance_and_drilldown(iam_env) -> None:
    """Group -> Subsidiary -> Plant inherits root_tenant_id & db_shard_key; cross-group drilldown is 403."""
    client, _app, _bus = iam_env

    # Create Group A on shard_01
    r_grp_a = await client.post(
        "/api/v1/tenants",
        json={
            "code": "grp-alpha",
            "name": "Alpha Group",
            "tenant_type": "GROUP",
            "db_shard_key": "shard_01",
            "feature_flags": ["hazard", "ai_copilot"],
        },
    )
    assert r_grp_a.status_code == 201, r_grp_a.text
    grp_a = r_grp_a.json()
    assert grp_a["root_tenant_id"] == grp_a["id"]
    assert grp_a["db_shard_key"] == "shard_01"
    assert grp_a["depth"] == 0

    # Child Subsidiary under Group A (inherits root_tenant_id and shard_01)
    r_sub_a = await client.post(
        "/api/v1/tenants",
        json={
            "code": "sub-east",
            "name": "East Subsidiary",
            "tenant_type": "SUBSIDIARY",
            "parent_id": grp_a["id"],
            "feature_flags": ["hazard"],
        },
    )
    assert r_sub_a.status_code == 201, r_sub_a.text
    sub_a = r_sub_a.json()
    assert sub_a["root_tenant_id"] == grp_a["id"]
    assert sub_a["db_shard_key"] == "shard_01"
    assert sub_a["depth"] == 1
    assert sub_a["path"].startswith(f"{grp_a['path']}.")

    # Grandchild Plant under East Subsidiary
    r_plant_a = await client.post(
        "/api/v1/tenants",
        json={
            "code": "plant-01",
            "name": "Plant 01",
            "tenant_type": "PLANT",
            "parent_id": sub_a["id"],
            "feature_flags": ["hazard"],
        },
    )
    assert r_plant_a.status_code == 201, r_plant_a.text
    plant_a = r_plant_a.json()
    assert plant_a["root_tenant_id"] == grp_a["id"]
    assert plant_a["db_shard_key"] == "shard_01"
    assert plant_a["depth"] == 2
    assert plant_a["path"].startswith(f"{sub_a['path']}.")

    # Create unrelated Group B on shard_02
    r_grp_b = await client.post(
        "/api/v1/tenants",
        json={
            "code": "grp-beta",
            "name": "Beta Group",
            "tenant_type": "GROUP",
            "db_shard_key": "shard_02",
            "feature_flags": ["hazard"],
        },
    )
    assert r_grp_b.status_code == 201
    grp_b = r_grp_b.json()

    # Valid drilldown: Group A -> Plant 01 allowed
    r_ok = await client.get(
        f"/api/v1/tenants/{plant_a['id']}/drilldown-check",
        params={
            "actor_root_tenant_id": grp_a["id"],
            "actor_scope_path": grp_a["path"],
            "enforce": True,
        },
    )
    assert r_ok.status_code == 200
    assert r_ok.json()["allowed"] is True

    # Cross-group drilldown: Group A -> Group B blocked (403)
    r_blocked = await client.get(
        f"/api/v1/tenants/{grp_b['id']}/drilldown-check",
        params={
            "actor_root_tenant_id": grp_a["id"],
            "actor_scope_path": grp_a["path"],
            "enforce": True,
        },
    )
    assert r_blocked.status_code == 403

    # Descendants query returns Group A, Sub East, and Plant 01
    r_desc = await client.get(f"/api/v1/tenants/{grp_a['id']}/descendants")
    assert r_desc.status_code == 200
    desc_ids = {t["id"] for t in r_desc.json()}
    assert desc_ids == {grp_a["id"], sub_a["id"], plant_a["id"]}


async def test_auth_flows_login_switch_refresh_kickout_mfa_contractor_and_apikey(iam_env) -> None:
    """Verify login, multi-tenant switch, refresh rotation, kick-out, TOTP MFA, contractor guard, API Key."""
    client, _app, _bus = iam_env

    grp_a = (
        await client.post(
            "/api/v1/tenants",
            json={"code": "grp-a", "name": "Group A", "tenant_type": "GROUP", "db_shard_key": "shard_01"},
        )
    ).json()
    plant_1 = (
        await client.post(
            "/api/v1/tenants",
            json={"code": "p1", "name": "Plant 1", "tenant_type": "PLANT", "parent_id": grp_a["id"]},
        )
    ).json()
    grp_b = (
        await client.post(
            "/api/v1/tenants",
            json={"code": "grp-b", "name": "Group B", "tenant_type": "GROUP", "db_shard_key": "shard_02"},
        )
    ).json()

    # Create Group Admin user
    admin_user = (
        await client.post(
            "/api/v1/users",
            json={
                "tenant_id": grp_a["id"],
                "username": "alice_admin",
                "display_name": "Alice Admin",
                "password": "StrongPassword!123",
                "email": "alice@alpha.com",
            },
        )
    ).json()
    # Give Alice a group-scoped role so she can drill down to Plant 1
    perm_r = (
        await client.post(
            "/api/v1/permissions",
            json={"code": "ehs:hazard:read", "service_name": "hazard-service"},
            headers=platform_admin_headers(_make_iam_settings().internal_context_secret),
        )
    ).json()
    assert perm_r["code"] == "ehs:hazard:read"
    role_grp = (
        await client.post(
            "/api/v1/roles",
            json={
                "tenant_id": grp_a["id"],
                "code": "grp_admin",
                "name": "Group Admin",
                "permission_codes": ["ehs:hazard:read"],
                "data_scopes": [{"module_key": "hazard", "scope_type": DataScopeType.TENANT_SUBTREE}],
            },
        )
    ).json()
    r_assign = await client.post(
        "/api/v1/user-roles",
        json={
            "user_id": admin_user["id"],
            "role_id": role_grp["id"],
            "tenant_id": grp_a["id"],
            "granted_scope_path": grp_a["path"],
        },
    )
    assert r_assign.status_code == 201

    # 1) Password login
    r_login = await client.post(
        "/api/v1/auth/login",
        json={
            "username": "alice_admin",
            "password": "StrongPassword!123",
            "root_tenant_id": grp_a["id"],
        },
    )
    assert r_login.status_code == 200, r_login.text
    tokens = r_login.json()
    assert tokens["effective_tenant_id"] == grp_a["id"]
    assert tokens["db_shard_key"] == "shard_01"

    # 2) Multi-tenant discovery & valid switch to Plant 1 + cross-group switch blocked (403)
    auth_headers = {"Authorization": f"Bearer {tokens['access_token']}"}
    r_discover = await client.get("/api/v1/auth/tenants", headers=auth_headers)
    assert r_discover.status_code == 200
    discovered_ids = {t["tenant_id"] for t in r_discover.json()}
    assert {grp_a["id"], plant_1["id"]}.issubset(discovered_ids)
    assert grp_b["id"] not in discovered_ids

    r_switch_ok = await client.post(
        "/api/v1/auth/switch-tenant",
        headers=auth_headers,
        json={"target_tenant_id": plant_1["id"]},
    )
    assert r_switch_ok.status_code == 200
    assert r_switch_ok.json()["effective_tenant_id"] == plant_1["id"]

    r_switch_cross = await client.post(
        "/api/v1/auth/switch-tenant",
        headers=auth_headers,
        json={"target_tenant_id": grp_b["id"]},
    )
    assert r_switch_cross.status_code == 403

    # 3) Refresh token rotation & replay detection + instant kick-out
    old_refresh = tokens["refresh_token"]
    r_ref = await client.post("/api/v1/auth/refresh", json={"refresh_token": old_refresh})
    assert r_ref.status_code == 200
    new_refresh = r_ref.json()["refresh_token"]
    assert new_refresh != old_refresh

    # Replaying already rotated refresh token must fail (401)
    r_replay = await client.post("/api/v1/auth/refresh", json={"refresh_token": old_refresh})
    assert r_replay.status_code == 401

    # Fresh login followed by instant kick-out revokes sessions and rejects refresh
    r_login2 = await client.post(
        "/api/v1/auth/login",
        json={"username": "alice_admin", "password": "StrongPassword!123", "root_tenant_id": grp_a["id"]},
    )
    ref_before_kick = r_login2.json()["refresh_token"]
    r_kick = await client.post(f"/api/v1/auth/kick-out/{admin_user['id']}")
    assert r_kick.status_code == 200
    assert r_kick.json()["revoked_sessions"] >= 1
    r_ref_after_kick = await client.post("/api/v1/auth/refresh", json={"refresh_token": ref_before_kick})
    assert r_ref_after_kick.status_code == 401

    # 4) TOTP MFA enrollment, step-up verification, and login enforcement
    r_enroll = await client.post(f"/api/v1/auth/mfa/enroll/{admin_user['id']}")
    assert r_enroll.status_code == 200
    mfa_secret = r_enroll.json()["secret"]
    totp = pyotp.TOTP(mfa_secret)

    # Verify TOTP step-up enables MFA
    r_mfa_bad = await client.post(
        f"/api/v1/auth/mfa/verify/{admin_user['id']}",
        json={"totp_code": "000000"},
    )
    assert r_mfa_bad.status_code in (400, 401, 403)

    r_mfa_ok = await client.post(
        f"/api/v1/auth/mfa/verify/{admin_user['id']}",
        json={"totp_code": totp.now()},
    )
    assert r_mfa_ok.status_code == 200
    assert r_mfa_ok.json()["verified"] is True

    # Login without TOTP now fails when MFA is enabled, and succeeds with valid TOTP
    r_no_totp = await client.post(
        "/api/v1/auth/login",
        json={"username": "alice_admin", "password": "StrongPassword!123", "root_tenant_id": grp_a["id"]},
    )
    assert r_no_totp.status_code in (401, 403)

    r_with_totp = await client.post(
        "/api/v1/auth/login",
        json={
            "username": "alice_admin",
            "password": "StrongPassword!123",
            "root_tenant_id": grp_a["id"],
            "totp_code": totp.now(),
        },
    )
    assert r_with_totp.status_code == 200
    assert r_with_totp.json()["mfa_verified"] is True

    # 5) External Contractor guard: exam not passed OR expired -> blocked
    future = (datetime.now(UTC) + timedelta(days=10)).isoformat()
    past = (datetime.now(UTC) - timedelta(days=1)).isoformat()

    await client.post(
        "/api/v1/users",
        json={
            "tenant_id": plant_1["id"],
            "username": "contractor_no_exam",
            "display_name": "Contractor No Exam",
            "password": "Pass!1234",
            "user_type": "CONTRACTOR",
            "safety_exam_passed": False,
            "contractor_valid_until": future,
        },
    )
    r_c1 = await client.post(
        "/api/v1/auth/login",
        json={"username": "contractor_no_exam", "password": "Pass!1234", "root_tenant_id": grp_a["id"]},
    )
    assert r_c1.status_code == 403

    await client.post(
        "/api/v1/users",
        json={
            "tenant_id": plant_1["id"],
            "username": "contractor_expired",
            "display_name": "Contractor Expired",
            "password": "Pass!1234",
            "user_type": "CONTRACTOR",
            "safety_exam_passed": True,
            "contractor_valid_until": past,
        },
    )
    r_c2 = await client.post(
        "/api/v1/auth/login",
        json={"username": "contractor_expired", "password": "Pass!1234", "root_tenant_id": grp_a["id"]},
    )
    assert r_c2.status_code == 403

    await client.post(
        "/api/v1/users",
        json={
            "tenant_id": plant_1["id"],
            "username": "contractor_valid",
            "display_name": "Contractor Valid",
            "password": "Pass!1234",
            "user_type": "CONTRACTOR",
            "safety_exam_passed": True,
            "contractor_valid_until": future,
        },
    )
    r_c3 = await client.post(
        "/api/v1/auth/login",
        json={"username": "contractor_valid", "password": "Pass!1234", "root_tenant_id": grp_a["id"]},
    )
    assert r_c3.status_code == 200

    # 6) M2M API Key creation, authentication, and revocation
    r_key = await client.post(
        "/api/v1/auth/api-keys",
        json={
            "tenant_id": plant_1["id"],
            "name": "Gas Sensor Gateway",
            "scopes": ["ehs:hazard:create"],
            "actor_type": "IOT",
        },
    )
    assert r_key.status_code == 201
    key_data = r_key.json()
    raw_key = key_data["raw_api_key"]

    r_key_auth = await client.post("/api/v1/auth/api-keys/authenticate", json={"api_key": raw_key})
    assert r_key_auth.status_code == 200
    assert r_key_auth.json()["tenant_id"] == plant_1["id"]
    assert r_key_auth.json()["actor_type"] == "IOT"
    assert r_key_auth.json()["signed_internal_context"]

    r_key_rev = await client.delete(f"/api/v1/auth/api-keys/{key_data['id']}")
    assert r_key_rev.status_code == 200
    r_key_after = await client.post("/api/v1/auth/api-keys/authenticate", json={"api_key": raw_key})
    assert r_key_after.status_code in (401, 403)


async def test_governance_anti_escalation_static_sod_delegation_and_offboarding(iam_env) -> None:
    """Verify Delegated Admin anti-escalation, Static SoD, Temporary Delegation certs/expiry, Offboarding."""
    client, _app, bus = iam_env

    grp = (
        await client.post(
            "/api/v1/tenants",
            json={
                "code": "gov-grp",
                "name": "Gov Group",
                "tenant_type": "GROUP",
                "db_shard_key": "shard_01",
                "feature_flags": ["hazard"],
            },
        )
    ).json()

    for code in ["ehs:hazard:read", "ehs:hazard:rectify", "ehs:hazard:close", "iam:admin:root"]:
        await client.post(
            "/api/v1/permissions",
            json={"code": code, "service_name": "hazard-service", "package_feature_key": "hazard"},
            headers=platform_admin_headers(_make_iam_settings().internal_context_secret),
        )

    role_junior = (
        await client.post(
            "/api/v1/roles",
            json={
                "tenant_id": grp["id"],
                "code": "junior_admin",
                "name": "Junior Admin",
                "permission_codes": ["ehs:hazard:read"],
                "data_scopes": [{"module_key": "hazard", "scope_type": DataScopeType.TENANT}],
            },
        )
    ).json()
    role_super = (
        await client.post(
            "/api/v1/roles",
            json={
                "tenant_id": grp["id"],
                "code": "super_admin",
                "name": "Super Admin",
                "permission_codes": ["ehs:hazard:read", "iam:admin:root"],
                "data_scopes": [{"module_key": "hazard", "scope_type": DataScopeType.TENANT}],
            },
        )
    ).json()
    role_rectifier = (
        await client.post(
            "/api/v1/roles",
            json={
                "tenant_id": grp["id"],
                "code": "hazard_rectifier",
                "name": "Hazard Rectifier",
                "permission_codes": ["ehs:hazard:read", "ehs:hazard:rectify"],
                "data_scopes": [{"module_key": "hazard", "scope_type": DataScopeType.TENANT}],
            },
        )
    ).json()
    role_closer = (
        await client.post(
            "/api/v1/roles",
            json={
                "tenant_id": grp["id"],
                "code": "hazard_closer",
                "name": "Hazard Closer",
                "permission_codes": ["ehs:hazard:read", "ehs:hazard:close"],
                "data_scopes": [{"module_key": "hazard", "scope_type": DataScopeType.TENANT}],
            },
        )
    ).json()

    future_cert = (datetime.now(UTC) + timedelta(days=90)).isoformat()
    junior_user = (
        await client.post(
            "/api/v1/users",
            json={
                "tenant_id": grp["id"],
                "username": "junior",
                "display_name": "Junior",
                "password": "Pwd!123",
            },
        )
    ).json()
    target_user = (
        await client.post(
            "/api/v1/users",
            json={
                "tenant_id": grp["id"],
                "username": "worker",
                "display_name": "Worker",
                "password": "Pwd!123",
            },
        )
    ).json()
    senior_cert_user = (
        await client.post(
            "/api/v1/users",
            json={
                "tenant_id": grp["id"],
                "username": "senior_mgr",
                "display_name": "Senior Mgr",
                "password": "Pwd!123",
                "abac_certs": {"safety_officer": {"valid_until": future_cert}},
            },
        )
    ).json()
    deputy_cert_user = (
        await client.post(
            "/api/v1/users",
            json={
                "tenant_id": grp["id"],
                "username": "deputy_mgr",
                "display_name": "Deputy Mgr",
                "password": "Pwd!123",
                "abac_certs": {"safety_officer": {"valid_until": future_cert}},
            },
        )
    ).json()

    # Assign junior_admin to junior_user (system bootstrap)
    await client.post(
        "/api/v1/user-roles",
        json={"user_id": junior_user["id"], "role_id": role_junior["id"], "tenant_id": grp["id"]},
    )

    # 1) Delegated Admin Anti-Escalation: junior_user CANNOT grant super_admin to target_user
    r_esc = await client.post(
        "/api/v1/user-roles",
        json={
            "user_id": target_user["id"],
            "role_id": role_super["id"],
            "tenant_id": grp["id"],
            "grantor_user_id": junior_user["id"],
            "enforce_anti_escalation": True,
        },
    )
    assert r_esc.status_code == 403

    # 2) Static SoD: hazard_rectifier & hazard_closer cannot both be assigned to target_user
    r_sod = await client.post(
        "/api/v1/governance/sod-rules",
        json={
            "root_tenant_id": grp["id"],
            "code": "STATIC_SOD_HAZARD",
            "name": "Rectifier vs Closer Static SoD",
            "rule_type": "STATIC_ROLE",
            "conflict_items": ["hazard_rectifier", "hazard_closer"],
            "enforcement_mode": "BLOCK",
        },
    )
    assert r_sod.status_code == 201

    assert (
        await client.post(
            "/api/v1/user-roles",
            json={"user_id": target_user["id"], "role_id": role_rectifier["id"], "tenant_id": grp["id"]},
        )
    ).status_code == 201
    r_sod_block = await client.post(
        "/api/v1/user-roles",
        json={"user_id": target_user["id"], "role_id": role_closer["id"], "tenant_id": grp["id"]},
    )
    assert r_sod_block.status_code == 409

    # 3) Temporary Delegation: require_same_cert enforced + expiry checked in snapshot
    await client.post(
        "/api/v1/user-roles",
        json={"user_id": senior_cert_user["id"], "role_id": role_closer["id"], "tenant_id": grp["id"]},
    )
    now = datetime.now(UTC)

    # target_user lacks safety_officer cert -> delegation blocked (403)
    r_del_fail = await client.post(
        "/api/v1/governance/delegations",
        json={
            "tenant_id": grp["id"],
            "delegator_id": senior_cert_user["id"],
            "delegatee_id": target_user["id"],
            "scope_modules": ["hazard"],
            "required_cert_keys": ["safety_officer"],
            "require_same_cert": True,
            "valid_from": (now - timedelta(hours=1)).isoformat(),
            "valid_until": (now + timedelta(days=3)).isoformat(),
        },
    )
    assert r_del_fail.status_code == 403

    # deputy_cert_user holds matching cert -> delegation succeeds and appears in snapshot
    r_del_ok = await client.post(
        "/api/v1/governance/delegations",
        json={
            "tenant_id": grp["id"],
            "delegator_id": senior_cert_user["id"],
            "delegatee_id": deputy_cert_user["id"],
            "scope_modules": ["hazard"],
            "required_cert_keys": ["safety_officer"],
            "require_same_cert": True,
            "valid_from": (now - timedelta(hours=1)).isoformat(),
            "valid_until": (now + timedelta(days=3)).isoformat(),
        },
    )
    assert r_del_ok.status_code == 201
    snap_deputy = (
        await client.get(
            "/internal/v1/authz/snapshot",
            params={"user_id": deputy_cert_user["id"], "target_tenant_id": grp["id"]},
        )
    ).json()
    assert "ehs:hazard:close" in snap_deputy["action_perms"]
    assert senior_cert_user["id"] in snap_deputy["delegated_from"]

    # Expired delegation does NOT grant permissions
    r_del_exp = await client.post(
        "/api/v1/governance/delegations",
        json={
            "tenant_id": grp["id"],
            "delegator_id": senior_cert_user["id"],
            "delegatee_id": junior_user["id"],
            "scope_modules": ["hazard"],
            "require_same_cert": False,
            "valid_from": (now - timedelta(days=5)).isoformat(),
            "valid_until": (now - timedelta(days=1)).isoformat(),
        },
    )
    assert r_del_exp.status_code == 201
    snap_junior = (
        await client.get(
            "/internal/v1/authz/snapshot",
            params={"user_id": junior_user["id"], "target_tenant_id": grp["id"]},
        )
    ).json()
    assert "ehs:hazard:close" not in snap_junior["action_perms"]

    # 4) One-click Offboarding revokes sessions, bumps perm_version, emits UserOffboarded event
    login_res = await client.post(
        "/api/v1/auth/login",
        json={"username": "worker", "password": "Pwd!123", "root_tenant_id": grp["id"]},
    )
    assert login_res.status_code == 200
    worker_refresh = login_res.json()["refresh_token"]
    old_ver = login_res.json()["perm_version"]

    r_off = await client.post(
        f"/api/v1/governance/users/{target_user['id']}/offboard",
        json={"reason": "Left company"},
    )
    assert r_off.status_code == 200
    off_data = r_off.json()
    assert off_data["status"] == "OFFBOARDED"
    assert off_data["revoked_sessions"] >= 1
    assert off_data["new_perm_version"] > old_ver

    # Refresh token is dead & login is blocked
    r_ref_dead = await client.post("/api/v1/auth/refresh", json={"refresh_token": worker_refresh})
    assert r_ref_dead.status_code == 401
    r_login_dead = await client.post(
        "/api/v1/auth/login",
        json={"username": "worker", "password": "Pwd!123", "root_tenant_id": grp["id"]},
    )
    assert r_login_dead.status_code in (401, 403)

    # EventBus received UserOffboarded event
    offboard_events = [e for e in bus.published_events if e.event_type == "UserOffboarded"]
    assert len(offboard_events) == 1
    assert offboard_events[0].payload["user_id"] == target_user["id"]


async def test_compiled_snapshot_whatif_simulator_and_audit_hash_chain_tamper_detection(iam_env) -> None:
    """Verify Package ∩ Role perms, expired cert filtering, 8-level DataScope, Simulator, Audit hash chain."""
    client, app, _bus = iam_env

    # Tenant only enabled "hazard" feature (NOT "esg_carbon")
    grp = (
        await client.post(
            "/api/v1/tenants",
            json={
                "code": "snap-grp",
                "name": "Snapshot Group",
                "tenant_type": "GROUP",
                "db_shard_key": "shard_01",
                "feature_flags": ["hazard"],
            },
        )
    ).json()

    # Org: Department tree & SiteGrid tree
    dept_root = (
        await client.post("/api/v1/departments", json={"tenant_id": grp["id"], "code": "ops", "name": "Ops"})
    ).json()
    dept_child = (
        await client.post(
            "/api/v1/departments",
            json={
                "tenant_id": grp["id"],
                "code": "ops-chem",
                "name": "Chem Ops",
                "parent_id": dept_root["id"],
            },
        )
    ).json()
    site_a = (
        await client.post(
            "/api/v1/site-grids",
            json={"tenant_id": grp["id"], "code": "zone-a", "name": "Zone A", "risk_grade": "HIGH"},
        )
    ).json()

    # Permissions: one in enabled package "hazard", one in disabled package "esg_carbon"
    await client.post(
        "/api/v1/permissions",
        json={"code": "ehs:hazard:read", "service_name": "hazard-service", "package_feature_key": "hazard"},
        headers=platform_admin_headers(_make_iam_settings().internal_context_secret),
    )
    await client.post(
        "/api/v1/permissions",
        json={"code": "ehs:esg:export", "service_name": "esg-service", "package_feature_key": "esg_carbon"},
        headers=platform_admin_headers(_make_iam_settings().internal_context_secret),
    )

    role = (
        await client.post(
            "/api/v1/roles",
            json={
                "tenant_id": grp["id"],
                "code": "ehs_inspector",
                "name": "EHS Inspector",
                "permission_codes": ["ehs:hazard:read", "ehs:esg:export"],
                "data_scopes": [
                    {"module_key": "hazard", "scope_type": DataScopeType.DEPT_SUBTREE},
                    {"module_key": "inspection", "scope_type": DataScopeType.SITE_GRID},
                ],
                "field_mask_policy": {
                    "hazard": {
                        "reporter_real_name": FieldVisibility.HIDDEN,
                        "estimated_cost": FieldVisibility.MASKED,
                    }
                },
            },
        )
    ).json()

    future = (datetime.now(UTC) + timedelta(days=60)).isoformat()
    past = (datetime.now(UTC) - timedelta(days=5)).isoformat()
    inspector = (
        await client.post(
            "/api/v1/users",
            json={
                "tenant_id": grp["id"],
                "username": "inspector_1",
                "display_name": "Inspector One",
                "password": "Pwd!123",
                "dept_id": dept_root["id"],
                "site_ids": [site_a["id"]],
                "abac_certs": {
                    "valid_cert": {"valid_until": future},
                    "expired_cert": {"valid_until": past},
                },
            },
        )
    ).json()
    await client.post(
        "/api/v1/user-roles",
        json={"user_id": inspector["id"], "role_id": role["id"], "tenant_id": grp["id"]},
    )

    # 1) CompiledAuthzSnapshot accuracy
    r_snap = await client.get(
        "/internal/v1/authz/snapshot",
        params={"user_id": inspector["id"], "target_tenant_id": grp["id"]},
    )
    assert r_snap.status_code == 200
    snap = r_snap.json()
    # Package ∩ Role perms: hazard:read included, esg:export excluded because feature disabled
    assert "ehs:hazard:read" in snap["action_perms"]
    assert "ehs:esg:export" not in snap["action_perms"]
    # Expired ABAC cert filtered out; valid cert preserved
    certs = snap["abac_facts"].get("certs", {})
    assert "valid_cert" in certs
    assert "expired_cert" not in certs
    # DEPT_SUBTREE resolved both parent and child dept IDs
    hazard_scope = snap["data_scopes"]["hazard"]
    assert hazard_scope["scope_type"] == "DEPT_SUBTREE"
    assert set(hazard_scope["allowed_dept_ids"]) == {dept_root["id"], dept_child["id"]}
    # SITE_GRID resolved user's site_ids
    insp_scope = snap["data_scopes"]["inspection"]
    assert insp_scope["scope_type"] == "SITE_GRID"
    assert site_a["id"] in insp_scope["allowed_site_ids"]

    # 2) What-If Permission Simulator decision chain
    r_sim_allow = await client.post(
        "/api/v1/simulator/evaluate",
        json={
            "user_id": inspector["id"],
            "target_tenant_id": grp["id"],
            "perm_code": "ehs:hazard:read",
            "module_key": "hazard",
            "resource_attrs": {"dept_id": dept_child["id"]},
            "required_cert_key": "valid_cert",
        },
    )
    assert r_sim_allow.status_code == 200
    sim_allow = r_sim_allow.json()
    assert sim_allow["allowed"] is True
    assert len(sim_allow["decision_chain"]) >= 4
    assert all(step["passed"] for step in sim_allow["decision_chain"])

    r_sim_deny = await client.post(
        "/api/v1/simulator/evaluate",
        json={
            "user_id": inspector["id"],
            "target_tenant_id": grp["id"],
            "perm_code": "ehs:esg:export",
            "module_key": "hazard",
        },
    )
    assert r_sim_deny.status_code == 200
    sim_deny = r_sim_deny.json()
    assert sim_deny["allowed"] is False
    assert any(not step["passed"] for step in sim_deny["decision_chain"])

    # 3) Audit Log SHA-256 hash chain verification + tamper detection
    r_logs = await client.get("/api/v1/audit/logs", params={"tenant_id": grp["id"]})
    assert r_logs.status_code == 200
    logs = r_logs.json()
    assert len(logs) >= 2

    r_verify_ok = await client.get("/api/v1/audit/verify", params={"tenant_id": grp["id"]})
    assert r_verify_ok.status_code == 200
    assert r_verify_ok.json()["valid"] is True
    assert r_verify_ok.json()["checked_entries"] >= 2

    # Simulate DB attacker tampering with an audit log action field directly in DB
    target_log_id = logs[0]["id"]
    async with app.state.db.session_factory() as db_sess:
        await db_sess.execute(
            update(AuditLog).where(AuditLog.id == target_log_id).values(action="TAMPERED_ACTION")
        )
        await db_sess.commit()

    r_verify_tampered = await client.get("/api/v1/audit/verify", params={"tenant_id": grp["id"]})
    assert r_verify_tampered.status_code == 200
    tampered = r_verify_tampered.json()
    assert tampered["valid"] is False
    assert tampered["broken_entry_id"] == target_log_id
