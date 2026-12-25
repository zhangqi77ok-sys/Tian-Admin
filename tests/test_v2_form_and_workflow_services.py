"""E2E tests for v2 form-service & workflow-service (slots, formulas, Outbox, SoD, ReBAC)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx
import pytest
from form_service.formula import FormulaSecurityError, evaluate_safe_formula
from form_service.main import create_form_app
from form_service.models import FormBase
from sqlalchemy.ext.asyncio import create_async_engine
from tian_kernel.authz import InMemoryRebacProvider
from tian_kernel.messaging import InMemoryEventBroker
from workflow_service.main import create_workflow_app
from workflow_service.models import WorkflowBase


def test_safe_formula_sandbox_allows_math_and_blocks_injection() -> None:
    assert (
        evaluate_safe_formula(
            "round(qty * unit_price * (1 + tax_rate), 2)", {"qty": 3, "unit_price": 100.5, "tax_rate": 0.1}
        )
        == 331.65
    )
    assert evaluate_safe_formula("upper(coalesce(code, 'na'))", {"code": "ab-1"}) == "AB-1"

    with pytest.raises(FormulaSecurityError):
        evaluate_safe_formula("__import__('os').system('echo pwn')", {})
    with pytest.raises(FormulaSecurityError):
        evaluate_safe_formula("x.__class__.__mro__", {"x": 1})


async def test_form_and_workflow_full_event_driven_lifecycle() -> None:
    form_engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    wf_engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with form_engine.begin() as conn:
        await conn.run_sync(FormBase.metadata.create_all)
    async with wf_engine.begin() as conn:
        await conn.run_sync(WorkflowBase.metadata.create_all)

    shared_broker = InMemoryEventBroker()
    rebac = InMemoryRebacProvider()
    form_app = create_form_app(engine=form_engine, broker=shared_broker)
    wf_app = create_workflow_app(engine=wf_engine, broker=shared_broker, rebac=rebac)

    async with (
        httpx.AsyncClient(transport=httpx.ASGITransport(app=form_app), base_url="http://form") as f_cli,
        httpx.AsyncClient(transport=httpx.ASGITransport(app=wf_app), base_url="http://wf") as w_cli,
    ):
        # 1. Create dynamic form definition with elastic index slots & computed formula
        r = await f_cli.post(
            "/api/v1/forms/definitions",
            json={
                "tenant_id": "t_1",
                "form_key": "expense_claim",
                "title": "费用报销单",
                "json_schema": {
                    "type": "object",
                    "properties": {
                        "dept": {"type": "string"},
                        "qty": {"type": "number"},
                        "price": {"type": "number"},
                        "total": {"type": "number"},
                    },
                    "required": ["dept", "qty", "price", "total"],
                },
                "index_mapping": {
                    "str_slots": {"str_1": "dept"},
                    "num_slots": {"num_1": "total"},
                    "dt_slots": {},
                },
                "formula_rules": {"total": "round(qty * price, 2)"},
            },
        )
        assert r.status_code == 201

        # 2. Create 2-step approval workflow (Node 1: OR_SIGN with SLA, Node 2: END)
        r = await w_cli.post(
            "/api/v1/workflows/definitions",
            json={
                "tenant_id": "t_1",
                "wf_key": "expense_claim",
                "name": "报销审批流",
                "form_key": "expense_claim",
                "graph_dsl": {
                    "nodes": [
                        {"id": "n_start", "type": "start", "data": {"label": "开始"}},
                        {
                            "id": "n_mgr",
                            "type": "approval",
                            "data": {
                                "label": "经理审批",
                                "assignees": ["u_mgr"],
                                "approval_mode": "OR_SIGN",
                                "sla_minutes": 60,
                                "escalation_assignee_id": "u_director",
                            },
                        },
                        {"id": "n_end", "type": "end", "data": {"label": "结束"}},
                    ],
                    "edges": [
                        {"source": "n_start", "target": "n_mgr"},
                        {"source": "n_mgr", "target": "n_end"},
                    ],
                },
            },
        )
        assert r.status_code == 201

        # 3. Submit form record (auto-computes total=250.0, fills slots, writes Outbox, triggers workflow!)
        r = await f_cli.post(
            "/api/v1/forms/records",
            json={
                "tenant_id": "t_1",
                "form_key": "expense_claim",
                "title": "差旅报销",
                "reporter_id": "u_emp",
                "form_data": {"dept": "R&D", "qty": 2, "price": 125.0},
                "start_workflow": True,
            },
        )
        assert r.status_code == 201
        rec = r.json()
        assert rec["form_data"]["total"] == 250.0
        assert rec["slots"]["str_1"] == "R&D"
        assert rec["slots"]["num_1"] == 250.0
        assert rec["biz_status"] == "PENDING_APPROVAL"

        # 4. Fast Core SQL list query filtering on elastic slots
        r = await f_cli.get(
            "/api/v1/forms/records",
            params={
                "tenant_id": "t_1",
                "form_key": "expense_claim",
                "str_1": "R&D",
                "num_1_gte": 200.0,
                "sort_by": "num_1",
            },
        )
        assert r.status_code == 200
        assert r.json()["total"] == 1

        # 5. Verify flat todo read-model was populated for u_mgr
        r = await w_cli.get(
            "/api/v1/workflows/tasks/todo", params={"tenant_id": "t_1", "assignee_id": "u_mgr"}
        )
        assert r.status_code == 200
        todos = r.json()
        assert len(todos) == 1
        task_id = todos[0]["id"]

        # 6. Add-sign u_finance -> grants ReBAC viewer/approver automatically & switches node to AND_SIGN
        r = await w_cli.post(
            f"/api/v1/workflows/tasks/{task_id}/action",
            json={
                "tenant_id": "t_1",
                "actor_id": "u_mgr",
                "action": "ADD_SIGN",
                "target_user_id": "u_finance",
            },
        )
        assert r.status_code == 200
        added_task_id = r.json()["added_task_id"]
        assert await rebac.check("t_1", "user:u_finance", "viewer", f"form_record:{rec['id']}") is True

        # 7. u_mgr approves -> still RUNNING because u_finance (AND_SIGN) hasn't approved yet
        r = await w_cli.post(
            f"/api/v1/workflows/tasks/{task_id}/action",
            json={"tenant_id": "t_1", "actor_id": "u_mgr", "action": "APPROVE", "comment": "ok"},
        )
        assert r.status_code == 200
        assert r.json()["instance_status"] == "RUNNING"

        # 8. u_finance approves -> workflow finishes -> form biz_status becomes APPROVED!
        r = await w_cli.post(
            f"/api/v1/workflows/tasks/{added_task_id}/action",
            json={"tenant_id": "t_1", "actor_id": "u_finance", "action": "APPROVE", "comment": "approved"},
        )
        assert r.status_code == 200
        assert r.json()["instance_status"] == "APPROVED"

        r = await f_cli.get(f"/api/v1/forms/records/{rec['id']}", params={"tenant_id": "t_1"})
        assert r.status_code == 200
        assert r.json()["biz_status"] == "APPROVED"

        # 9. Test SLA escalation & Dynamic SoD on a second submission
        r2 = await f_cli.post(
            "/api/v1/forms/records",
            json={
                "tenant_id": "t_1",
                "form_key": "expense_claim",
                "title": "自审测试单",
                "reporter_id": "u_mgr",
                "form_data": {"dept": "R&D", "qty": 1, "price": 50.0},
                "start_workflow": True,
            },
        )
        assert r2.status_code == 201
        todos2 = (
            await w_cli.get(
                "/api/v1/workflows/tasks/todo", params={"tenant_id": "t_1", "assignee_id": "u_mgr"}
            )
        ).json()
        sod_task_id = todos2[0]["id"]

        # Dynamic SoD: u_mgr is initiator so cannot self-approve!
        sod_resp = await w_cli.post(
            f"/api/v1/workflows/tasks/{sod_task_id}/action",
            json={"tenant_id": "t_1", "actor_id": "u_mgr", "action": "APPROVE"},
        )
        assert sod_resp.status_code == 403

        # SLA escalation after +2 hours reassigns to u_director
        future_iso = (datetime.now(UTC) + timedelta(hours=2)).isoformat()
        esc_resp = await w_cli.post("/api/v1/workflows/sla/escalate", params={"now_iso": future_iso})
        assert esc_resp.status_code == 200
        assert esc_resp.json()["escalated_count"] == 1

    await form_engine.dispose()
    await wf_engine.dispose()


async def test_v2_workflow_accepts_console_assignee_ids_graph_dsl() -> None:
    """Console React Flow graphs store assigneeIds/approvalMode; v2 engine must spawn those tasks."""
    wf_engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with wf_engine.begin() as conn:
        await conn.run_sync(WorkflowBase.metadata.create_all)

    wf_app = create_workflow_app(
        engine=wf_engine, broker=InMemoryEventBroker(), rebac=InMemoryRebacProvider()
    )
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=wf_app), base_url="http://wf"
        ) as w_cli:
            created = await w_cli.post(
                "/api/v1/workflows/definitions",
                json={
                    "tenant_id": "t_console",
                    "wf_key": "console_leave",
                    "name": "请假审批",
                    "graph_dsl": {
                        "nodes": [
                            {
                                "id": "start_1",
                                "type": "start",
                                "data": {"label": "发起", "nodeType": "start"},
                            },
                            {
                                "id": "approve_1",
                                "type": "approval",
                                "data": {
                                    "label": "主管审批",
                                    "nodeType": "approval",
                                    "approvalMode": "OR_SIGN",
                                    "assigneeType": "USER",
                                    "assigneeIds": ["u_lead"],
                                },
                            },
                            {"id": "end_1", "type": "end", "data": {"label": "结束", "nodeType": "end"}},
                        ],
                        "edges": [
                            {"id": "e1", "source": "start_1", "target": "approve_1"},
                            {"id": "e2", "source": "approve_1", "target": "end_1"},
                        ],
                    },
                },
            )
            assert created.status_code == 201, created.text
            started = await w_cli.post(
                "/api/v1/workflows/instances",
                json={
                    "tenant_id": "t_console",
                    "wf_key": "console_leave",
                    "biz_type": "FORM_RECORD",
                    "biz_id": "rec_console_1",
                    "title": "请假单",
                    "initiator_id": "u_emp",
                    "variables": {},
                },
            )
            assert started.status_code == 201, started.text
            assert started.json()["tasks"], started.text
            todos = (
                await w_cli.get(
                    "/api/v1/workflows/tasks/todo",
                    params={"tenant_id": "t_console", "assignee_id": "u_lead"},
                )
            ).json()
            assert len(todos) == 1
            assert todos[0]["assignee_id"] == "u_lead"
    finally:
        await wf_engine.dispose()
