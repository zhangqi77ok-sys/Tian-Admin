"""Tests for Explicit Deny Override data-permission rules (ROLE / POSITION / USER)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx
from iam_service.main import create_app
from iam_service.seed import seed_demo_data


async def test_data_deny_override_role_position_user_and_expiry() -> None:
    app = create_app(database_url="sqlite+aiosqlite:///:memory:", auto_create_schema=True)
    await app.state.db.init_schema()
    meta = await seed_demo_data(app)
    ga_id = meta["tenants"]["group_a"]["id"]
    p2_id = meta["tenants"]["plant_2"]["id"]
    director_id = meta["users"]["director_a"]["id"]
    director_pos_id = next(iter(meta["positions"].values()))

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://iam.test",
        ) as client:
            # Baseline snapshot: director_a can see plant_2 under group_a subtree
            s0 = (
                await client.get(
                    "/internal/v1/authz/snapshot",
                    params={"user_id": director_id, "target_tenant_id": ga_id},
                )
            ).json()
            v0 = s0["perm_version"]
            assert any(p2_id in sc.get("allowed_tenant_ids", []) for sc in s0["data_scopes"].values())

            # 1) Add USER ROW_SCOPE deny rule excluding plant_2
            r_row = await client.post(
                "/api/v1/governance/deny-rules",
                json={
                    "tenant_id": ga_id,
                    "subject_type": "USER",
                    "subject_id": director_id,
                    "module_key": "*",
                    "rule_type": "ROW_SCOPE",
                    "target_spec": {"exclude_tenant_ids": [p2_id]},
                    "reason": "利益回避",
                },
            )
            assert r_row.status_code == 201, r_row.text
            row_rule_id = r_row.json()["id"]

            # 2) Add POSITION FIELD deny rule hiding salary
            r_fld = await client.post(
                "/api/v1/governance/deny-rules",
                json={
                    "tenant_id": ga_id,
                    "subject_type": "POSITION",
                    "subject_id": director_pos_id,
                    "module_key": "*",
                    "rule_type": "FIELD",
                    "target_spec": {"fields": {"salary": "HIDDEN", "phone": "MASKED"}},
                    "reason": "薪酬保密",
                },
            )
            assert r_fld.status_code == 201, r_fld.text

            # 3) Add expired CONDITION rule (must NOT apply!)
            r_exp = await client.post(
                "/api/v1/governance/deny-rules",
                json={
                    "tenant_id": ga_id,
                    "subject_type": "USER",
                    "subject_id": director_id,
                    "module_key": "*",
                    "rule_type": "CONDITION",
                    "target_spec": {"expr": "amount > 5000"},
                    "expires_at": (datetime.now(UTC) - timedelta(days=1)).isoformat(),
                },
            )
            assert r_exp.status_code == 201

            s1 = (
                await client.get(
                    "/internal/v1/authz/snapshot",
                    params={"user_id": director_id, "target_tenant_id": ga_id},
                )
            ).json()
            assert s1["perm_version"] > v0
            assert p2_id in s1["excluded_tenant_ids"]
            assert all(p2_id not in sc.get("allowed_tenant_ids", []) for sc in s1["data_scopes"].values())
            assert s1["field_policies"]["*"]["salary"] == "HIDDEN"
            assert s1["field_policies"]["*"]["phone"] == "MASKED"
            assert len(s1["exclude_conditions"]) == 0  # expired rule ignored
            assert len(s1["deny_reasons"]) == 2

            # 4) Delete ROW_SCOPE rule -> plant_2 access restored
            assert (await client.delete(f"/api/v1/governance/deny-rules/{row_rule_id}")).status_code == 200
            s2 = (
                await client.get(
                    "/internal/v1/authz/snapshot",
                    params={"user_id": director_id, "target_tenant_id": ga_id},
                )
            ).json()
            assert p2_id not in s2["excluded_tenant_ids"]
    finally:
        await app.state.db.dispose()
