"""P0：RLS 必须真正生效——策略 fail-closed、FORCE、监听器接线。

此前的问题：迁移 0007 的策略在 app.system_bypass 未设置时默认放行、
allow_subtree_read=true 时全表放行（跨集团）、没有 FORCE（表属主
绕过），且 IAM/form/workflow 引擎根本没接 attach_pg_rls_listener，
无 ctx 的查询照样执行。RLS 只是摆设。
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text
from tian_auth_sdk.context import ActorType, TenantContext, tenant_context_scope
from tian_auth_sdk.rls import is_system_bypass_active, system_bypass_scope
from tian_auth_sdk.service_auth import install_service_auth

REPO = Path(__file__).resolve().parents[1]
MIGRATION = (
    REPO
    / "services/iam-service/alembic/versions/20261228_0008_rls_fail_closed.py"
)


def _load_migration():
    spec = importlib.util.spec_from_file_location("rls_0008", MIGRATION)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _ctx(**overrides) -> TenantContext:
    base = dict(
        user_id="u1",
        actor_tenant_id="plant1",
        effective_tenant_id="plant1",
        root_tenant_id="group-a",
        effective_tenant_path="/group-a/plant1/",
        db_shard_key="shard_01",
        perm_version=1,
        trace_id="t1",
    )
    base.update(overrides)
    return TenantContext(**base)


def test_migration_policy_fail_closed_force_and_covers_root_tables() -> None:
    """新迁移：未设 GUC 不放行、子树读不跨集团、FORCE、覆盖全部带 root 的表。"""
    import iam_service.models  # noqa: F401  # 注册全部模型
    from iam_service.models.base import IAMBase

    migration = _load_migration()
    root_tables = {
        table.name
        for table in IAMBase.metadata.tables.values()
        if "root_tenant_id" in table.columns
    }
    assert set(migration.RLS_TABLES) == root_tables

    predicate = migration.POLICY_PREDICATE.lower()
    # 未设置 system_bypass 时绝不能默认放行
    assert "coalesce(current_setting('app.system_bypass', true), 'true')" not in predicate
    assert "current_setting('app.system_bypass', true) = 'true'" in predicate
    # 子树读只能在本集团内，不能单独构成全表放行条件
    assert "allow_subtree_read" not in predicate
    # root 为空的行只对系统 bypass 可见，不对所有租户放行
    assert "root_tenant_id is null" not in predicate
    assert "root_tenant_id = nullif(current_setting('app.current_root_tenant_id', true), '')" in predicate

    statements = "\n".join(migration.upgrade_statements()).lower()
    for table in migration.RLS_TABLES:
        assert f"alter table {table} force row level security" in statements
        assert f"create policy p_tenant_isolation on {table}" in statements


async def test_iam_engine_listener_fail_closed_without_ctx(monkeypatch) -> None:
    """IAM 引擎接监听器：鉴权开启无 ctx 查询直接拒绝，ctx/bypass/开发模式放行。"""
    from iam_service.database import IAMDatabase
    from tian_auth_sdk.context import SecurityContextMissingError

    monkeypatch.setenv("SERVICE_AUTH_REQUIRED", "true")
    db = IAMDatabase.from_url("sqlite+aiosqlite:///:memory:")
    try:
        with pytest.raises(SecurityContextMissingError):
            async with db.session_factory() as session:
                await session.execute(text("SELECT 1"))

        with tenant_context_scope(_ctx()):
            async with db.session_factory() as session:
                assert (await session.execute(text("SELECT 1"))).scalar() == 1

        with system_bypass_scope():
            async with db.session_factory() as session:
                assert (await session.execute(text("SELECT 1"))).scalar() == 1

        # 显式关闭鉴权的本地开发模式保持兼容
        monkeypatch.setenv("SERVICE_AUTH_REQUIRED", "false")
        async with db.session_factory() as session:
            assert (await session.execute(text("SELECT 1"))).scalar() == 1
    finally:
        await db.dispose()


def test_rls_guc_params_platform_and_system_bypass_others_scoped() -> None:
    """平台超管与 SYSTEM 上下文才 bypass；普通租户（含子树读）只锁本集团。"""
    from tian_auth_sdk.rls import rls_guc_params

    normal = rls_guc_params(_ctx(allow_subtree_read=True))
    assert normal["system_bypass"] == "false"
    assert normal["root_tenant_id"] == "group-a"

    platform = rls_guc_params(
        _ctx(
            actor_tenant_id="platform",
            effective_tenant_id="platform",
            root_tenant_id="platform",
            effective_tenant_path="/platform/",
        )
    )
    assert platform["system_bypass"] == "true"

    system = rls_guc_params(_ctx(actor_type=ActorType.SYSTEM))
    assert system["system_bypass"] == "true"


def test_exempt_auth_paths_run_in_system_bypass_scope(monkeypatch) -> None:
    """登录/刷新等豁免路径无 ctx 却必须查用户表：中间件显式给 bypass 作用域。

    非豁免路径在开发模式无 ctx 时不得拿到 bypass。
    """
    monkeypatch.setenv("SERVICE_AUTH_REQUIRED", "false")
    app = FastAPI()
    install_service_auth(app, exempt_paths={"/api/v1/auth/login"})

    @app.post("/api/v1/auth/login")
    async def login() -> dict:
        return {"bypass": is_system_bypass_active()}

    @app.get("/api/v1/things")
    async def things() -> dict:
        return {"bypass": is_system_bypass_active()}

    client = TestClient(app)
    assert client.post("/api/v1/auth/login").json() == {"bypass": True}
    assert client.get("/api/v1/things").json() == {"bypass": False}
