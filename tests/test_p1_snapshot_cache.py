"""P1 回归测试：IAM 内权限快照编译必须走缓存，不能每请求现编译。

compile_snapshot 被每个管理端点守卫、菜单、登录与内部快照端点
调用，修复前每次都跑十余次查询现编译。修复后：TTL 内命中只做
1 次 perm_version 校验查询；perm_version 被 bump（权限变更）后
立即失效重编译；并发冷启动单飞；调用方篡改返回值不污染缓存；
显式传入 now（模拟/时间旅行）绕过缓存。
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime

import pytest
from iam_service.config import IAMSettings
from iam_service.main import create_app
from iam_service.seed import seed_demo_data
from sqlalchemy import event
from tian_auth_sdk.events import InMemoryEventBus
from tian_auth_sdk.rls import system_bypass_scope

JWT_SECRET = "test-jwt-secret-for-snapshot-cache-0123456789"
INTERNAL_SECRET = "test-internal-secret-for-snapshot-cache-0123"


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
            blind_index_secret="test-blind-index-secret-0123456789",
            pbkdf2_iterations=5_000,
        ),
        auto_create_schema=False,
    )
    await app.state.db.init_schema()
    meta = await seed_demo_data(app)
    yield app, meta
    await app.state.db.dispose()


def _count_queries(app) -> list[int]:
    counter = [0]

    @event.listens_for(app.state.db.engine.sync_engine, "before_cursor_execute")
    def _count(conn, cursor, statement, parameters, context, executemany):  # noqa: ANN001, ANN202
        counter[0] += 1

    return counter


async def test_snapshot_cached_within_ttl_and_copy_isolated(seeded) -> None:
    app, meta = seeded
    compiler = app.state.container.rbac_compiler
    officer_id = meta["users"]["officer_p1"]["id"]
    plant_1 = meta["tenants"]["plant_1"]["id"]
    counter = _count_queries(app)

    with system_bypass_scope():
        async with app.state.db.session_factory() as session:
            counter[0] = 0
            first = await compiler.compile_snapshot(session, officer_id, plant_1)
            cold_queries = counter[0]
            counter[0] = 0
            second = await compiler.compile_snapshot(session, officer_id, plant_1)
            hit_queries = counter[0]

    assert cold_queries >= 5, f"冷编译应是多次查询，实测 {cold_queries}"
    assert hit_queries == 1, f"缓存命中只应做 perm_version 校验，实测 {hit_queries} 次查询"
    assert second.action_perms == first.action_perms
    assert second.perm_version == first.perm_version

    # 调用方篡改返回值不得污染缓存
    second.action_perms.append("evil:perm:grant")
    with system_bypass_scope():
        async with app.state.db.session_factory() as session:
            third = await compiler.compile_snapshot(session, officer_id, plant_1)
    assert "evil:perm:grant" not in third.action_perms


async def test_perm_version_bump_invalidates_snapshot_cache(seeded) -> None:
    app, meta = seeded
    compiler = app.state.container.rbac_compiler
    officer_id = meta["users"]["officer_p1"]["id"]
    plant_1 = meta["tenants"]["plant_1"]["id"]
    counter = _count_queries(app)

    with system_bypass_scope():
        async with app.state.db.session_factory() as session:
            first = await compiler.compile_snapshot(session, officer_id, plant_1)
        # 模拟权限变更：bump 后旧快照必须立即失效，不能等 TTL
        async with app.state.db.session_factory() as session:
            new_version = await compiler.bump_perm_version(
                session, officer_id, first.root_tenant_id
            )
            await session.commit()
        async with app.state.db.session_factory() as session:
            counter[0] = 0
            refreshed = await compiler.compile_snapshot(session, officer_id, plant_1)
            refresh_queries = counter[0]

    assert refreshed.perm_version == new_version > first.perm_version
    assert refresh_queries > 1, "bump 后应重编译而不是命中旧缓存"


async def test_snapshot_cold_start_single_flight_and_now_bypass(seeded, monkeypatch) -> None:
    app, meta = seeded
    compiler = app.state.container.rbac_compiler
    officer_id = meta["users"]["officer_p1"]["id"]
    plant_1 = meta["tenants"]["plant_1"]["id"]

    compile_count = [0]
    original = compiler._compile_snapshot_impl

    async def counting_impl(session, user_id, target_tenant_id, *, now=None):
        compile_count[0] += 1
        # 放大并发冷启动的击穿窗口
        await asyncio.sleep(0.01)
        return await original(session, user_id, target_tenant_id, now=now)

    monkeypatch.setattr(compiler, "_compile_snapshot_impl", counting_impl)

    async def one_compile():
        with system_bypass_scope():
            async with app.state.db.session_factory() as session:
                return await compiler.compile_snapshot(session, officer_id, plant_1)

    results = await asyncio.gather(*(one_compile() for _ in range(20)))
    assert all(r.user_id == officer_id for r in results)
    assert compile_count[0] == 1, f"并发冷启动应单飞只编译一次，实测 {compile_count[0]} 次"

    # 显式 now 是模拟/时间旅行语义，必须绕过缓存现编译
    with system_bypass_scope():
        async with app.state.db.session_factory() as session:
            await compiler.compile_snapshot(
                session, officer_id, plant_1, now=datetime.now(UTC)
            )
    assert compile_count[0] == 2
