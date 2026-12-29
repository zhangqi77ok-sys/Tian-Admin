"""P1 回归测试：子树解析必须把路径谓词下推到 SQL，不能全表加载后内存过滤。

list_descendants / resolve_department_subtree / resolve_site_grid_subtree
修复前把整个集团（或租户）的行全部查回 Python 再用 is_path_within
过滤，集团越大每请求搬运越多无关行，且 rbac 编译路径上反复调用。
修复后 SQL 须带路径相等/前缀谓词（走已有的 root+path / tenant+path
复合索引），只返回子树行；同时下划线是 LIKE 通配符，路径含下划线时
不得误匹配（如 a_b 不得匹配 axb 的子节点），同名前缀兄弟
（plant 与 plant2）也不得误入。
"""

from __future__ import annotations

import pytest
from iam_service.config import IAMSettings
from iam_service.main import create_app
from iam_service.models.org import Department, SiteGrid
from iam_service.models.tenant import Tenant
from iam_service.seed import seed_demo_data
from sqlalchemy import event
from tian_auth_sdk.events import InMemoryEventBus
from tian_auth_sdk.rls import system_bypass_scope

JWT_SECRET = "test-jwt-secret-for-subtree-pushdown"
INTERNAL_SECRET = "test-internal-secret-for-subtree-pushdown"


@pytest.fixture
async def seeded(monkeypatch):
    monkeypatch.setenv("JWT_SECRET", JWT_SECRET)
    monkeypatch.setenv("INTERNAL_AUTH_SECRET", INTERNAL_SECRET)
    app = create_app(
        database_url="sqlite+aiosqlite:///:memory:",
        event_bus=InMemoryEventBus(),
        settings=IAMSettings(
            database_url="sqlite+aiosqlite:///:memory:",
            jwt_secret=JWT_SECRET,
            internal_context_secret=INTERNAL_SECRET,
            blind_index_secret="test-blind-index-secret",
            pbkdf2_iterations=5_000,
        ),
        auto_create_schema=False,
    )
    await app.state.db.init_schema()
    meta = await seed_demo_data(app)
    yield app, meta
    await app.state.db.dispose()


def _capture_statements(app) -> list[str]:
    statements: list[str] = []

    @event.listens_for(app.state.db.engine.sync_engine, "before_cursor_execute")
    def _capture(conn, cursor, statement, parameters, context, executemany):  # noqa: ANN001, ANN202
        statements.append(statement)

    return statements


def _tenant(tid: str, root: str, path: str, *, status: str = "ACTIVE", drilldown: bool = True) -> Tenant:
    return Tenant(
        id=tid,
        code=tid,
        name=tid,
        tenant_type="PLANT",
        parent_id=None,
        root_tenant_id=root,
        path=path,
        depth=path.count("."),
        allow_group_drilldown=drilldown,
        status=status,
    )


async def test_list_descendants_pushes_path_predicate_to_sql(seeded) -> None:
    app, meta = seeded
    root = meta["tenants"]["group_a"]["id"]
    anchor = _tenant("t-anchor", root, "grp.a_b")
    rows = [
        anchor,
        _tenant("t-child", root, "grp.a_b.plant"),
        _tenant("t-grandchild", root, "grp.a_b.plant.line"),
        # 下划线通配陷阱：a_b 的 LIKE 若不转义会误匹配 axb 子树
        _tenant("t-trap", root, "grp.axb.plant"),
        # 同名前缀兄弟：plant2 不是 plant 的子节点
        _tenant("t-sibling-prefix", root, "grp.a_b2.plant"),
        _tenant("t-suspended", root, "grp.a_b.suspended", status="SUSPENDED"),
        _tenant("t-no-drilldown", root, "grp.a_b.secret", drilldown=False),
    ]
    # 大量无关兄弟行：修复前全部被查回内存
    rows += [_tenant(f"t-noise-{i}", root, f"grp.noise_{i}.plant") for i in range(50)]

    statements = _capture_statements(app)
    with system_bypass_scope():
        async with app.state.db.session_factory() as session:
            session.add_all(rows)
            await session.commit()

            statements.clear()
            result = await app.state.container.tenant_service.list_descendants(
                session, anchor.id
            )
            assert [t.id for t in result] == [
                "t-anchor",
                "t-child",
                "t-no-drilldown",
                "t-grandchild",
            ]
            tenant_selects = [
                s for s in statements if "FROM iam_tenants" in s and "WHERE" in s
            ]
            assert any("LIKE" in s.upper() for s in tenant_selects), (
                f"子树查询未把路径前缀谓词下推到 SQL：{tenant_selects}"
            )

            # include_self / active_only / drilldown 开关语义保持不变
            excluded = await app.state.container.tenant_service.list_descendants(
                session, anchor.id, include_self=False, require_drilldown_enabled=True
            )
            assert [t.id for t in excluded] == ["t-child", "t-grandchild"]
            with_inactive = await app.state.container.tenant_service.list_descendants(
                session, anchor.id, active_only=False
            )
            assert "t-suspended" in [t.id for t in with_inactive]


async def test_resolve_org_subtrees_push_path_predicate_to_sql(seeded) -> None:
    app, meta = seeded
    tenant_id = meta["tenants"]["plant_1"]["id"]
    root = meta["tenants"]["group_a"]["id"]

    def dept(did: str, path: str) -> Department:
        return Department(
            id=did,
            tenant_id=tenant_id,
            root_tenant_id=root,
            code=did,
            name=did,
            dept_path=path,
            depth=path.count("."),
        )

    def site(sid: str, path: str) -> SiteGrid:
        return SiteGrid(
            id=sid,
            tenant_id=tenant_id,
            root_tenant_id=root,
            code=sid,
            name=sid,
            site_path=path,
            depth=path.count("."),
        )

    statements = _capture_statements(app)
    with system_bypass_scope():
        async with app.state.db.session_factory() as session:
            session.add_all(
                [
                    dept("d-anchor", "hq.a_b"),
                    dept("d-child", "hq.a_b.team"),
                    dept("d-trap", "hq.axb.team"),
                    dept("d-sibling-prefix", "hq.a_b2.team"),
                    site("s-anchor", "plant.a_b"),
                    site("s-child", "plant.a_b.line"),
                    site("s-trap", "plant.axb.line"),
                ]
                + [dept(f"d-noise-{i}", f"hq.noise_{i}.team") for i in range(50)]
            )
            await session.commit()

            statements.clear()
            dept_ids = await app.state.container.org_service.resolve_department_subtree(
                session, tenant_id, ["d-anchor"]
            )
            assert dept_ids == ["d-anchor", "d-child"]
            dept_selects = [
                s for s in statements if "FROM iam_departments" in s and "WHERE" in s
            ]
            assert any("LIKE" in s.upper() for s in dept_selects), (
                f"部门子树查询未下推路径谓词：{dept_selects}"
            )

            statements.clear()
            site_ids = await app.state.container.org_service.resolve_site_grid_subtree(
                session, tenant_id, ["s-anchor", "s-unknown"]
            )
            # 未知种子 id 按既有语义原样保留
            assert site_ids == ["s-anchor", "s-child", "s-unknown"]
            site_selects = [
                s for s in statements if "FROM iam_site_grids" in s and "WHERE" in s
            ]
            assert any("LIKE" in s.upper() for s in site_selects), (
                f"网格子树查询未下推路径谓词：{site_selects}"
            )

            # 全部种子未知时原样返回，不查子树
            assert await app.state.container.org_service.resolve_department_subtree(
                session, tenant_id, ["d-unknown"]
            ) == ["d-unknown"]
            assert await app.state.container.org_service.resolve_site_grid_subtree(
                session, tenant_id, []
            ) == []
