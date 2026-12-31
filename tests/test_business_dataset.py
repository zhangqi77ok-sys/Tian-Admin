"""业务数据集回归测试：大数据量下分页、聚合、跨集团隔离与 AI 工具真值核对。

数据集见 tests/business_dataset.py（固定种子、双集团批量造数，只进
测试环境）。本测试把 API 返回与生成时记录的真值逐项核对：单据总数/
金额合计/状态分布、锚点用户待办/已办、用户列表分页与总数、IoT
设备在线/告警分布，并验证 AI 工具能查单据与待办且不跨集团。
"""

from __future__ import annotations

import httpx
import pytest
from business_dataset import build_iam_dataset, build_iot_dataset
from iam_service.config import IAMSettings
from iam_service.main import create_app
from iam_service.seed import DEMO_PASSWORD, seed_demo_data
from tian_auth_sdk.events import InMemoryEventBus

JWT_SECRET = "biz-dataset-jwt-secret-0123456789abcdef"
INTERNAL_SECRET = "biz-dataset-internal-secret-0123456789"


@pytest.fixture
async def biz(monkeypatch):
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
            blind_index_secret="biz-dataset-blind-secret-0123456789",
            pbkdf2_iterations=5_000,
        ),
        auto_create_schema=False,
    )
    await app.state.db.init_schema()
    meta = await seed_demo_data(app)
    truth = await build_iam_dataset(app, meta)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://iam.test") as client:
        headers = {}
        for name in ("officer_p1", "admin_b"):
            r = await client.post(
                "/api/v1/auth/login", json={"username": name, "password": DEMO_PASSWORD}
            )
            assert r.status_code == 200, r.text
            headers[name] = {"Authorization": f"Bearer {r.json()['access_token']}"}
        yield app, client, headers, meta, truth
    await app.state.db.dispose()


async def _page_all(client, path, headers, params=None):
    """按 limit=500 翻完整个列表，返回全部行。"""
    rows, offset = [], 0
    while True:
        r = await client.get(
            path, headers=headers, params={**(params or {}), "limit": 500, "offset": offset}
        )
        assert r.status_code == 200, r.text
        page = r.json()
        rows.extend(page)
        if len(page) < 500:
            return rows
        offset += 500


async def test_records_match_truth_and_stay_in_group(biz) -> None:
    _app, client, headers, _meta, truth = biz
    a, b = truth["groups"]["a"], truth["groups"]["b"]
    rows = await _page_all(
        client, "/api/v1/forms/records", headers["officer_p1"], {"form_key": a["form_key"]}
    )
    assert len(rows) == a["records"]
    assert sum(r["form_data"]["amount"] for r in rows) == a["record_amount_total"]
    for status, count in a["record_status"].items():
        got = await _page_all(
            client,
            "/api/v1/forms/records",
            headers["officer_p1"],
            {"form_key": a["form_key"], "biz_status": status},
        )
        assert len(got) == count, status
    # 跨集团不可见：A 集团账号查 B 的 form_key 只能得到 0 条
    leaked = await _page_all(
        client, "/api/v1/forms/records", headers["officer_p1"], {"form_key": b["form_key"]}
    )
    assert leaked == []
    # 默认分页有界
    r = await client.get("/api/v1/forms/records", headers=headers["officer_p1"])
    assert len(r.json()) == 100


async def test_anchor_todo_done_match_truth(biz) -> None:
    _app, client, headers, _meta, truth = biz
    a = truth["groups"]["a"]
    todo = await _page_all(client, "/api/v1/workflows/tasks/todo", headers["officer_p1"])
    done = await _page_all(client, "/api/v1/workflows/tasks/done", headers["officer_p1"])
    # 演示种子也可能给 officer 派任务，故断言数据集部分被包含且不跨集团
    assert len([t for t in todo if t["instance_title"].startswith("业务流程A-")]) == a["anchor_todo"]
    assert len([t for t in done if t["instance_title"].startswith("业务流程A-")]) == a["anchor_done"]
    assert all(not t["instance_title"].startswith("业务流程B-") for t in todo + done)


async def test_users_list_is_paged_with_total(biz) -> None:
    _app, client, headers, _meta, truth = biz
    a = truth["groups"]["a"]
    r = await client.get(
        "/api/v1/users", headers=headers["officer_p1"], params={"limit": 10, "offset": 10}
    )
    assert r.status_code == 200, r.text
    assert len(r.json()) == 10
    total = int(r.headers["x-total-count"])
    assert total >= a["users"]  # 含演示种子用户
    usernames = {u["username"] for u in r.json()}
    assert not any(name.startswith("biz_b_") for name in usernames)


async def test_ai_tools_query_records_and_todo(biz, monkeypatch) -> None:
    """AI 必须有查单据/待办的只读工具，且透传 Bearer 后只见本集团。"""
    from ai_service.core.contracts import ToolExecContext
    from ai_service.plugins.tools_iam import FormsListRecordsTool, WorkflowsListTodoTool

    app, _client, headers, _meta, truth = biz
    a = truth["groups"]["a"]
    token = headers["officer_p1"]["Authorization"].removeprefix("Bearer ")

    real_client = httpx.AsyncClient

    def _asgi_client(*args, **kwargs):
        kwargs.pop("timeout", None)
        return real_client(transport=httpx.ASGITransport(app=app), base_url="http://iam.test")

    monkeypatch.setattr(httpx, "AsyncClient", _asgi_client)
    ctx = ToolExecContext(
        tenant_id=a["root_tenant_id"],
        root_tenant_id=a["root_tenant_id"],
        session_id="biz-session",
        user_id=a["anchor_user_id"],
        trace_id="biz-test",
        bearer_token=token,
    )
    records = await FormsListRecordsTool(base_url="http://iam.test").execute(
        {"form_key": a["form_key"], "page_size": 5}, ctx
    )
    assert records["returned"] == 5
    assert records["total"] == a["records"]
    assert all(r["record_no"].startswith("BIZ-A-") for r in records["items"])
    todo = await WorkflowsListTodoTool(base_url="http://iam.test").execute(
        {"page_size": 5}, ctx
    )
    assert todo["returned"] == min(5, a["anchor_todo"])
    assert todo["total"] >= a["anchor_todo"]
    assert all("业务流程B-" not in t["instance_title"] for t in todo["items"])


async def test_iot_dataset_matches_truth(biz) -> None:
    from iot_service.models import IoTBase, IoTDevice, IoTTelemetry
    from sqlalchemy import func, select
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    _app, _client, _headers, meta, _truth = biz
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(IoTBase.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    iot_truth = await build_iot_dataset(factory, meta)
    async with factory() as session:
        for tag in ("a", "b"):
            g = iot_truth["groups"][tag]
            total = (
                await session.execute(
                    select(func.count())
                    .select_from(IoTDevice)
                    .where(IoTDevice.tenant_id == g["tenant_id"])
                )
            ).scalar_one()
            online = (
                await session.execute(
                    select(func.count())
                    .select_from(IoTDevice)
                    .where(
                        IoTDevice.tenant_id == g["tenant_id"],
                        IoTDevice.online_status == "ONLINE",
                    )
                )
            ).scalar_one()
            alarms = (
                await session.execute(
                    select(func.count())
                    .select_from(IoTTelemetry)
                    .join(IoTDevice, IoTTelemetry.device_id == IoTDevice.id)
                    .where(
                        IoTDevice.tenant_id == g["tenant_id"],
                        IoTTelemetry.is_alarm.is_(True),
                    )
                )
            ).scalar_one()
            assert (total, online, alarms) == (g["devices"], g["online"], g["alarm_telemetry"])
    await engine.dispose()
