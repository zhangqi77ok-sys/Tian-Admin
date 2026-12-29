"""P1 回归测试：高增长列表必须有界分页，实例列表不得逐条查任务与姓名。

单据 / 流程实例 / 待办 / 已办是随业务量无限增长的列表，修复前四个
端点全量返回，且实例列表对每条实例各查一次任务、一次处理人姓名
（2N+1 次查询）。修复后统一 limit/offset 分页（默认 100、上限 500，
与审计/文件列表口径一致），实例的任务与姓名各一次批量查询组装。
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx
import pytest
from iam_service.config import IAMSettings
from iam_service.main import create_app
from iam_service.models.form import FormDefinition, FormRecord
from iam_service.models.workflow import WfDefinition, WfInstance, WfTask
from iam_service.seed import DEMO_PASSWORD, seed_demo_data
from sqlalchemy import event, select
from tian_auth_sdk.events import InMemoryEventBus
from tian_auth_sdk.rls import system_bypass_scope

JWT_SECRET = "test-jwt-secret-for-pagination-0123456789"
INTERNAL_SECRET = "test-internal-secret-for-pagination-0123456789"
TOTAL = 120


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
            blind_index_secret="test-blind-index-secret-0123456789",
            pbkdf2_iterations=5_000,
        ),
        auto_create_schema=False,
    )
    await app.state.db.init_schema()
    meta = await seed_demo_data(app)
    group_a = meta["tenants"]["group_a"]["id"]
    officer_id = meta["users"]["officer_p1"]["id"]
    base = datetime(2026, 12, 1, tzinfo=UTC)
    with system_bypass_scope():
        async with app.state.db.session_factory() as session:
            form_def = (
                await session.execute(
                    select(FormDefinition).where(FormDefinition.root_tenant_id == group_a)
                )
            ).scalars().first()
            wf_def = (
                await session.execute(
                    select(WfDefinition).where(WfDefinition.root_tenant_id == group_a)
                )
            ).scalars().first()
            assert form_def is not None and wf_def is not None
            for i in range(TOTAL):
                ts = base + timedelta(minutes=i)
                session.add(
                    FormRecord(
                        tenant_id=group_a,
                        root_tenant_id=group_a,
                        form_def_id=form_def.id,
                        form_key=form_def.form_key,
                        record_no=f"FM-PAGE-{i:05d}",
                        title=f"分页单据 {i}",
                        reporter_id=officer_id,
                        form_data={},
                        created_at=ts,
                        updated_at=ts,
                    )
                )
                inst = WfInstance(
                    tenant_id=group_a,
                    root_tenant_id=group_a,
                    wf_def_id=wf_def.id,
                    wf_key=wf_def.wf_key,
                    biz_id=f"biz-{i}",
                    title=f"分页实例 {i}",
                    initiator_id=officer_id,
                    started_at=ts,
                )
                session.add(inst)
                await session.flush()
                session.add(
                    WfTask(
                        tenant_id=group_a,
                        root_tenant_id=group_a,
                        instance_id=inst.id,
                        node_id="approve",
                        node_name="审批",
                        execution_token_id=f"tok-{i}",
                        assignee_id=officer_id,
                        status="PENDING",
                        created_at=ts,
                    )
                )
            await session.commit()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://iam.test") as client:
        r = await client.post(
            "/api/v1/auth/login", json={"username": "officer_p1", "password": DEMO_PASSWORD}
        )
        assert r.status_code == 200, r.text
        headers = {"Authorization": f"Bearer {r.json()['access_token']}"}
        yield app, client, headers
    await app.state.db.dispose()


async def test_records_and_tasks_are_bounded_and_paged(seeded) -> None:
    _app, client, headers = seeded
    # 默认有界：不带参数最多返回 100 条（最新在前），不再全量 120 条
    r = await client.get("/api/v1/forms/records", headers=headers)
    assert r.status_code == 200, r.text
    assert len(r.json()) == 100
    assert r.json()[0]["title"] == f"分页单据 {TOTAL - 1}"

    page1 = (
        await client.get("/api/v1/forms/records", headers=headers, params={"limit": 5})
    ).json()
    page2 = (
        await client.get(
            "/api/v1/forms/records", headers=headers, params={"limit": 5, "offset": 5}
        )
    ).json()
    assert len(page1) == len(page2) == 5
    assert {x["id"] for x in page1}.isdisjoint({x["id"] for x in page2})

    todo = (
        await client.get("/api/v1/workflows/tasks/todo", headers=headers, params={"limit": 7})
    ).json()
    assert len(todo) == 7
    todo_default = (await client.get("/api/v1/workflows/tasks/todo", headers=headers)).json()
    assert len(todo_default) == 100

    # limit 上限钳制：超过 500 直接 422，与审计/文件列表口径一致
    r = await client.get("/api/v1/forms/records", headers=headers, params={"limit": 501})
    assert r.status_code == 422


async def test_instance_list_batches_tasks_and_names(seeded) -> None:
    app, client, headers = seeded
    statements: list[str] = []

    @event.listens_for(app.state.db.engine.sync_engine, "before_cursor_execute")
    def _capture(conn, cursor, statement, parameters, context, executemany):  # noqa: ANN001, ANN202
        statements.append(statement)

    r = await client.get(
        "/api/v1/workflows/instances", headers=headers, params={"limit": 10, "offset": 10}
    )
    assert r.status_code == 200, r.text
    rows = r.json()
    assert len(rows) == 10
    # 每条实例仍带自己的任务与处理人姓名，批量组装不丢数据
    assert all(len(x["tasks"]) == 1 and x["tasks"][0]["assignee_name"] for x in rows)
    task_queries = [s for s in statements if "wf_tasks" in s]
    user_queries = [s for s in statements if "iam_users" in s]
    # 修复前：10 条实例 = 10 次任务查询 + 10 次姓名查询；修复后各 1 次
    assert len(task_queries) == 1, task_queries
    assert len(user_queries) <= 2, user_queries  # 鉴权查本人 1 次 + 姓名批量 1 次
