"""P0 回归测试（第八轮）：表单单据/流程实例/审批任务的租户与归属校验。

此前单据、实例、任务端点完全信任请求体里的 reporter_id / initiator_id /
actor_id，且读端点不做集团过滤：低权限账号可冒充他人填报与发起流程、
替审批人通过/驳回、撤回他人流程，并跨集团读取单据与实例。
修复后身份只认签名 ctx，集团锁定 root，任务仅处理人可办，
撤回仅发起人（或持有管理权限者），转办目标须为同集团在职用户。
"""

from __future__ import annotations

import httpx
import pytest
from iam_service.config import IAMSettings
from iam_service.main import create_app
from iam_service.seed import DEMO_PASSWORD, seed_demo_data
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


async def _login(client: httpx.AsyncClient, username: str) -> dict[str, str]:
    r = await client.post(
        "/api/v1/auth/login", json={"username": username, "password": DEMO_PASSWORD}
    )
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _record_payload(tenant_id: str, reporter_id: str) -> dict:
    return {
        "tenant_id": tenant_id,
        "form_key": "expense_claim",
        "title": "归属校验报销单",
        "reporter_id": reporter_id,
        "form_data": {"applicant": "李华", "amount": 100, "reason": "市内交通"},
    }


async def test_record_identity_and_tenant_scope(seeded) -> None:
    client, meta = seeded
    group_a = meta["tenants"]["group_a"]["id"]
    group_b = meta["tenants"]["group_b"]["id"]
    officer_id = meta["users"]["officer_p1"]["id"]
    director_id = meta["users"]["director_a"]["id"]
    officer = await _login(client, "officer_p1")
    grid = await _login(client, "grid_p1")
    admin_b = await _login(client, "admin_b")

    # 冒充他人填报：reporter 必须被签名 ctx 覆盖为本人
    r = await client.post(
        "/api/v1/forms/records",
        headers=officer,
        json=_record_payload(group_a, director_id),
    )
    assert r.status_code == 201, r.text
    rec = r.json()
    assert rec["reporter_id"] == officer_id, rec

    # 跨集团填报一律拒绝
    r_cross = await client.post(
        "/api/v1/forms/records",
        headers=officer,
        json=_record_payload(group_b, officer_id),
    )
    assert r_cross.status_code == 403, r_cross.text

    # 跨集团读/改单据拒绝，列表不泄露
    r_get = await client.get(f"/api/v1/forms/records/{rec['id']}", headers=admin_b)
    assert r_get.status_code == 403, r_get.text
    r_put = await client.put(
        f"/api/v1/forms/records/{rec['id']}", headers=admin_b, json={"title": "篡改"}
    )
    assert r_put.status_code == 403, r_put.text
    r_list = await client.get("/api/v1/forms/records", headers=admin_b)
    assert r_list.status_code == 200, r_list.text
    assert all(item["id"] != rec["id"] for item in r_list.json())

    # 同集团非填报人（且无 sys:form:manage）不得改单据；填报人本人可改
    r_grid_put = await client.put(
        f"/api/v1/forms/records/{rec['id']}", headers=grid, json={"title": "篡改"}
    )
    assert r_grid_put.status_code == 403, r_grid_put.text
    r_own_put = await client.put(
        f"/api/v1/forms/records/{rec['id']}", headers=officer, json={"title": "本人修订"}
    )
    assert r_own_put.status_code == 200, r_own_put.text
    assert r_own_put.json()["title"] == "本人修订"

    # 匿名拒绝
    r_anon = await client.post(
        "/api/v1/forms/records", json=_record_payload(group_a, officer_id)
    )
    assert r_anon.status_code == 401, r_anon.text


async def test_workflow_task_ownership_and_scope(seeded) -> None:
    client, meta = seeded
    group_a = meta["tenants"]["group_a"]["id"]
    officer_id = meta["users"]["officer_p1"]["id"]
    director_id = meta["users"]["director_a"]["id"]
    admin_b_id = meta["users"]["admin_b"]["id"]
    officer = await _login(client, "officer_p1")
    director = await _login(client, "director_a")
    grid = await _login(client, "grid_p1")
    admin_b = await _login(client, "admin_b")

    # 冒充发起人：initiator 必须被签名 ctx 覆盖为本人；首节点处理人为 officer 本人
    r = await client.post(
        "/api/v1/workflows/instances/start",
        headers=officer,
        json={
            "tenant_id": group_a,
            "wf_key": "expense_approval",
            "biz_type": "MANUAL",
            "biz_id": "p0-ownership-1",
            "title": "归属校验流程",
            "initiator_id": director_id,
            "variables": {"amount": 100},
        },
    )
    assert r.status_code == 201, r.text
    inst = r.json()
    assert inst["initiator_id"] == officer_id, inst
    pending = [t for t in inst["tasks"] if t["status"] == "PENDING"]
    assert len(pending) == 1 and pending[0]["assignee_id"] == officer_id, inst
    task_id = pending[0]["id"]

    # 非处理人冒充 actor_id 审批、非发起人撤回、跨集团转办，全部拒绝
    for headers, name in ((grid, "grid_p1"), (director, "director_a")):
        r_act = await client.post(
            f"/api/v1/workflows/tasks/{task_id}/action",
            headers=headers,
            json={"actor_id": officer_id, "action": "APPROVE", "comment": "冒充通过"},
        )
        assert r_act.status_code == 403, f"{name}: {r_act.text}"
    r_withdraw = await client.post(
        f"/api/v1/workflows/instances/{inst['id']}/withdraw",
        headers=director,
        json={"actor_id": officer_id, "comment": "冒充撤回"},
    )
    assert r_withdraw.status_code == 403, r_withdraw.text
    r_delegate_cross = await client.post(
        f"/api/v1/workflows/tasks/{task_id}/action",
        headers=officer,
        json={
            "actor_id": officer_id,
            "action": "DELEGATE",
            "delegate_to_user_id": admin_b_id,
        },
    )
    assert r_delegate_cross.status_code == 403, r_delegate_cross.text

    # 待办列表只认 ctx：他人用 assignee_id 参数也查不到 officer 的任务
    r_todo_grid = await client.get(
        "/api/v1/workflows/tasks/todo",
        headers=grid,
        params={"assignee_id": officer_id},
    )
    assert r_todo_grid.status_code == 200, r_todo_grid.text
    assert all(t["id"] != task_id for t in r_todo_grid.json())
    r_todo_officer = await client.get("/api/v1/workflows/tasks/todo", headers=officer)
    assert any(t["id"] == task_id for t in r_todo_officer.json())

    # 跨集团读实例拒绝，实例列表不泄露
    r_get = await client.get(f"/api/v1/workflows/instances/{inst['id']}", headers=admin_b)
    assert r_get.status_code == 403, r_get.text
    r_list = await client.get("/api/v1/workflows/instances", headers=admin_b)
    assert all(item["id"] != inst["id"] for item in r_list.json())

    # 处理人本人转办给同集团 director 后，director 可正常审批（金额 <5000 直接归档）
    r_delegate = await client.post(
        f"/api/v1/workflows/tasks/{task_id}/action",
        headers=officer,
        json={
            "actor_id": director_id,
            "action": "DELEGATE",
            "delegate_to_user_id": director_id,
            "comment": "转总监处理",
        },
    )
    assert r_delegate.status_code == 200, r_delegate.text
    r_approve = await client.post(
        f"/api/v1/workflows/tasks/{task_id}/action",
        headers=director,
        json={"actor_id": officer_id, "action": "APPROVE", "comment": "同意"},
    )
    assert r_approve.status_code == 200, r_approve.text
    assert r_approve.json()["status"] == "APPROVED"

    # 发起人本人可撤回自己运行中的流程
    r2 = await client.post(
        "/api/v1/workflows/instances/start",
        headers=officer,
        json={
            "tenant_id": group_a,
            "wf_key": "expense_approval",
            "biz_type": "MANUAL",
            "biz_id": "p0-ownership-2",
            "title": "待撤回流程",
            "initiator_id": officer_id,
            "variables": {"amount": 100},
        },
    )
    assert r2.status_code == 201, r2.text
    inst2 = r2.json()
    r_wd = await client.post(
        f"/api/v1/workflows/instances/{inst2['id']}/withdraw",
        headers=officer,
        json={"actor_id": director_id, "comment": "本人撤回"},
    )
    assert r_wd.status_code == 200, r_wd.text
    assert r_wd.json()["status"] == "WITHDRAWN"

    # 匿名审批拒绝
    r_anon = await client.post(
        f"/api/v1/workflows/tasks/{task_id}/action",
        json={"actor_id": officer_id, "action": "APPROVE"},
    )
    assert r_anon.status_code == 401, r_anon.text
