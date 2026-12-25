"""Tests for Dynamic Form Management (Formily JSON Schema) & Workflow Engine (React Flow DAG)."""

from __future__ import annotations

import httpx
from iam_service.main import create_app
from iam_service.seed import seed_demo_data


async def test_form_and_workflow_end_to_end() -> None:
    app = create_app(database_url="sqlite+aiosqlite:///:memory:", auto_create_schema=True)
    await app.state.db.init_schema()
    meta = await seed_demo_data(app)
    ga_id = meta["tenants"]["group_a"]["id"]
    officer_id = meta["users"]["officer_p1"]["id"]
    director_id = meta["users"]["director_a"]["id"]

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://iam.test",
        ) as client:
            # 1) Demo form & workflow seeded
            defs = (await client.get("/api/v1/forms/definitions")).json()
            assert any(d["form_key"] == "expense_claim" and d["status"] == "PUBLISHED" for d in defs)
            wf_defs = (await client.get("/api/v1/workflows/definitions")).json()
            assert any(w["wf_key"] == "expense_approval" and w["is_published"] for w in wf_defs)

            # 2) Schema validation rejects missing required fields
            bad_rec = await client.post(
                "/api/v1/forms/records",
                json={
                    "tenant_id": ga_id,
                    "form_key": "expense_claim",
                    "title": "无效报销",
                    "reporter_id": officer_id,
                    "form_data": {"amount": 100},
                },
            )
            assert bad_rec.status_code == 400

            # 3) Valid form record submits cleanly
            good_rec = await client.post(
                "/api/v1/forms/records",
                json={
                    "tenant_id": ga_id,
                    "form_key": "expense_claim",
                    "title": "差旅报销 8000",
                    "reporter_id": officer_id,
                    "form_data": {"applicant": "李华", "amount": 8000, "reason": "出差培训"},
                },
            )
            assert good_rec.status_code == 201, good_rec.text
            rec_id = good_rec.json()["id"]

            # 4) Start workflow with amount=8000 (>=5000 triggers director branch!)
            r_inst = await client.post(
                "/api/v1/workflows/instances/start",
                json={
                    "tenant_id": ga_id,
                    "wf_key": "expense_approval",
                    "biz_type": "FORM_RECORD",
                    "biz_id": rec_id,
                    "title": "差旅报销审批",
                    "initiator_id": officer_id,
                    "variables": {"amount": 8000},
                },
            )
            assert r_inst.status_code == 201, r_inst.text
            inst = r_inst.json()
            assert inst["status"] == "RUNNING"
            assert inst["wf_version"] == 1
            assert len(inst["tasks"]) == 1
            assert inst["tasks"][0]["assignee_id"] == officer_id

            # Form record synced to IN_APPROVAL
            assert (await client.get(f"/api/v1/forms/records/{rec_id}")).json()["biz_status"] == "IN_APPROVAL"

            # 5) Approve dept step -> condition routes to director step!
            step1 = await client.post(
                f"/api/v1/workflows/tasks/{inst['tasks'][0]['id']}/action",
                json={"actor_id": officer_id, "action": "APPROVE", "comment": "初审通过"},
            )
            assert step1.status_code == 200
            inst2 = step1.json()
            pending2 = [t for t in inst2["tasks"] if t["status"] == "PENDING"]
            assert len(pending2) == 1
            assert pending2[0]["assignee_id"] == director_id

            # 6) Approve director step -> instance APPROVED & form record synced!
            step2 = await client.post(
                f"/api/v1/workflows/tasks/{pending2[0]['id']}/action",
                json={"actor_id": director_id, "action": "APPROVE", "comment": "终审通过"},
            )
            assert step2.status_code == 200
            assert step2.json()["status"] == "APPROVED"
            assert (await client.get(f"/api/v1/forms/records/{rec_id}")).json()["biz_status"] == "APPROVED"
    finally:
        await app.state.db.dispose()


async def test_form_submit_with_start_workflow_auto_opens_approval() -> None:
    """Submitting a bound form with start_workflow=True must create the approval instance immediately."""
    app = create_app(database_url="sqlite+aiosqlite:///:memory:", auto_create_schema=True)
    await app.state.db.init_schema()
    meta = await seed_demo_data(app)
    ga_id = meta["tenants"]["group_a"]["id"]
    officer_id = meta["users"]["officer_p1"]["id"]

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://iam.test",
        ) as client:
            rec = await client.post(
                "/api/v1/forms/records",
                json={
                    "tenant_id": ga_id,
                    "form_key": "expense_claim",
                    "title": "自动发起审批",
                    "reporter_id": officer_id,
                    "form_data": {"applicant": "李华", "amount": 800, "reason": "市内交通"},
                    "start_workflow": True,
                },
            )
            assert rec.status_code == 201, rec.text
            body = rec.json()
            assert body["biz_status"] == "IN_APPROVAL"
            assert body["workflow_inst_id"]

            todos = (
                await client.get("/api/v1/workflows/tasks/todo", params={"assignee_id": officer_id})
            ).json()
            assert any(
                t["instance_id"] == body["workflow_inst_id"] and t["status"] == "PENDING" for t in todos
            )
    finally:
        await app.state.db.dispose()
