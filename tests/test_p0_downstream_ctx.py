"""P0 回归测试（第十六轮）：下游服务租户身份只认签名 ctx。

独立 form-service / workflow-service 此前只靠中间件验「已登录」，
handler 却完全信任请求体/查询参数里的 tenant_id、root_tenant_id、
reporter_id、initiator_id、actor_id、assignee_id，并据此自造
TenantContext：任意低权限账号可跨集团建表单/流程定义、冒充他人
填报与发起、读他人待办、替审批人通过、触发全租户 SLA 升级。

修法：SDK 提供统一身份校验入口 enforce_ctx_identity，鉴权开启时
身份只认中间件注入的签名 ctx，请求体声称的租户/用户与 ctx 不一致
一律 403；SLA 升级是跨租户系统任务，只认 SYSTEM 上下文。显式关闭
鉴权的本地开发保持兼容（存量测试口径）。
"""

from __future__ import annotations

import httpx
import pytest
from form_service.main import create_form_app
from form_service.models import FormBase
from sqlalchemy.ext.asyncio import create_async_engine
from tian_auth_sdk.context import ActorType, TenantContext
from tian_auth_sdk.token import sign_internal_context
from tian_kernel.messaging import InMemoryEventBroker
from workflow_service.main import create_workflow_app
from workflow_service.models import WorkflowBase

INTERNAL_SECRET = "test-internal-secret-for-downstream-ctx-32b"
JWT_SECRET = "test-jwt-secret-for-downstream-ctx-32bytes!"


def _signed(user_id: str = "u_a", tenant_id: str = "t_a", root: str = "root_a",
            actor_type: ActorType = ActorType.HUMAN) -> dict[str, str]:
    ctx = TenantContext(
        user_id=user_id,
        actor_tenant_id=tenant_id,
        effective_tenant_id=tenant_id,
        root_tenant_id=root,
        effective_tenant_path=f"/{root}/{tenant_id}/",
        db_shard_key="shard_01",
        perm_version=1,
        trace_id="trace-downstream",
        actor_type=actor_type,
    )
    return {"X-Internal-Context": sign_internal_context(ctx, INTERNAL_SECRET)}


@pytest.fixture
async def clients(monkeypatch):
    monkeypatch.setenv("SERVICE_AUTH_REQUIRED", "true")
    monkeypatch.setenv("JWT_SECRET", JWT_SECRET)
    monkeypatch.setenv("INTERNAL_AUTH_SECRET", INTERNAL_SECRET)
    form_engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    wf_engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with form_engine.begin() as conn:
        await conn.run_sync(FormBase.metadata.create_all)
    async with wf_engine.begin() as conn:
        await conn.run_sync(WorkflowBase.metadata.create_all)
    broker = InMemoryEventBroker()
    form_app = create_form_app(engine=form_engine, broker=broker)
    wf_app = create_workflow_app(engine=wf_engine, broker=broker)
    async with (
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=form_app), base_url="http://form"
        ) as f_cli,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=wf_app), base_url="http://wf"
        ) as w_cli,
    ):
        yield f_cli, w_cli
    await form_engine.dispose()
    await wf_engine.dispose()


async def test_form_service_identity_only_from_ctx(clients) -> None:
    f_cli, _ = clients
    hdr = _signed()

    # 跨集团建定义：请求体声称他集团租户，必须拒绝
    r = await f_cli.post(
        "/api/v1/forms/definitions",
        headers=hdr,
        json={"tenant_id": "t_b", "root_tenant_id": "root_b",
              "form_key": "expense", "title": "报销"},
    )
    assert r.status_code == 403, r.text

    # 本集团建定义正常
    r = await f_cli.post(
        "/api/v1/forms/definitions",
        headers=hdr,
        json={"tenant_id": "t_a", "root_tenant_id": "root_a",
              "form_key": "expense", "title": "报销"},
    )
    assert r.status_code == 201, r.text

    # 冒充他人填报：reporter_id 与 ctx 用户不一致，必须拒绝
    r = await f_cli.post(
        "/api/v1/forms/records",
        headers=hdr,
        json={"tenant_id": "t_a", "root_tenant_id": "root_a",
              "form_key": "expense", "title": "单据", "reporter_id": "u_boss"},
    )
    assert r.status_code == 403, r.text

    # 本人填报正常，且跨集团读列表被拒
    r = await f_cli.post(
        "/api/v1/forms/records",
        headers=hdr,
        json={"tenant_id": "t_a", "root_tenant_id": "root_a",
              "form_key": "expense", "title": "单据", "reporter_id": "u_a"},
    )
    assert r.status_code == 201, r.text
    r = await f_cli.get(
        "/api/v1/forms/records", headers=hdr, params={"tenant_id": "t_b"}
    )
    assert r.status_code == 403, r.text
    r = await f_cli.get(
        "/api/v1/forms/definitions", headers=hdr, params={"tenant_id": "t_b"}
    )
    assert r.status_code == 403, r.text


async def test_workflow_service_identity_only_from_ctx(clients) -> None:
    _, w_cli = clients
    hdr = _signed()
    graph = {
        "nodes": [
            {"id": "start", "type": "start"},
            {"id": "approve", "type": "approval",
             "data": {"label": "审批", "assignees": ["u_mgr"]}},
            {"id": "end", "type": "end"},
        ],
        "edges": [
            {"source": "start", "target": "approve"},
            {"source": "approve", "target": "end"},
        ],
    }

    # 跨集团建流程定义必须拒绝；本集团正常
    r = await w_cli.post(
        "/api/v1/workflows/definitions",
        headers=hdr,
        json={"tenant_id": "t_b", "root_tenant_id": "root_b",
              "wf_key": "expense_wf", "name": "报销审批", "graph_dsl": graph},
    )
    assert r.status_code == 403, r.text
    r = await w_cli.post(
        "/api/v1/workflows/definitions",
        headers=hdr,
        json={"tenant_id": "t_a", "root_tenant_id": "root_a",
              "wf_key": "expense_wf", "name": "报销审批", "graph_dsl": graph},
    )
    assert r.status_code == 201, r.text

    # 冒充他人发起必须拒绝；本人发起正常
    r = await w_cli.post(
        "/api/v1/workflows/instances",
        headers=hdr,
        json={"tenant_id": "t_a", "root_tenant_id": "root_a",
              "wf_key": "expense_wf", "biz_id": "rec-1", "title": "报销",
              "initiator_id": "u_boss"},
    )
    assert r.status_code == 403, r.text
    r = await w_cli.post(
        "/api/v1/workflows/instances",
        headers=hdr,
        json={"tenant_id": "t_a", "root_tenant_id": "root_a",
              "wf_key": "expense_wf", "biz_id": "rec-1", "title": "报销",
              "initiator_id": "u_a"},
    )
    assert r.status_code == 201, r.text
    task_id = r.json()["tasks"][0]["id"]

    # 读他人待办必须拒绝（assignee 只认 ctx）
    r = await w_cli.get(
        "/api/v1/workflows/tasks/todo",
        headers=hdr,
        params={"tenant_id": "t_a", "assignee_id": "u_mgr"},
    )
    assert r.status_code == 403, r.text

    # 冒充审批人通过必须拒绝；审批人本人（同集团 ctx）正常
    r = await w_cli.post(
        f"/api/v1/workflows/tasks/{task_id}/action",
        headers=hdr,
        json={"tenant_id": "t_a", "actor_id": "u_mgr", "action": "APPROVE"},
    )
    assert r.status_code == 403, r.text
    r = await w_cli.post(
        f"/api/v1/workflows/tasks/{task_id}/action",
        headers=_signed(user_id="u_mgr"),
        json={"tenant_id": "t_a", "actor_id": "u_mgr", "action": "APPROVE"},
    )
    assert r.status_code == 200, r.text

    # SLA 升级是跨租户系统任务：普通用户拒绝，SYSTEM 上下文放行
    r = await w_cli.post("/api/v1/workflows/sla/escalate", headers=hdr)
    assert r.status_code == 403, r.text
    r = await w_cli.post(
        "/api/v1/workflows/sla/escalate",
        headers=_signed(user_id="scheduler", tenant_id="platform",
                        root="platform", actor_type=ActorType.SYSTEM),
    )
    assert r.status_code == 200, r.text
