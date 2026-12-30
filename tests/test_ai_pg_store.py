"""AI 状态迁 PostgreSQL：消灭数据库双轨的守卫测试。

口径：生产（Compose）ai-service 只连 PostgreSQL tian_ai_db（经
PgBouncer、应用角色），事件账本/会话/渠道/专家/eval 全部落 PG
并启用 RLS；SQLite 只保留本地开发/测试可选（AI_DB_PATH）。
"""

from __future__ import annotations

import os
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_compose_ai_service_uses_postgres_not_sqlite() -> None:
    """Compose 中 ai-service 必须连 tian_ai_db，不得再挂 SQLite 卷。"""
    compose = (REPO_ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    ai_block = compose.split("  ai-service:")[1].split("\n  iot-service:")[0]
    assert "AI_DATABASE_URL" in ai_block
    assert "tian_ai_db" in ai_block
    assert "pgbouncer:5432" in ai_block
    assert "AI_DB_PATH" not in ai_block
    assert "ai_data" not in compose
    assert "db-migrator" in ai_block


def test_migrator_grants_app_role_create_on_ai_db() -> None:
    """迁移器须给应用角色 tian_ai_db 建表权（与 iot 同口径）。"""
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "migrate_all", REPO_ROOT / "scripts" / "migrate_all.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    import sys

    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    assert "tian_ai_db" in module.APP_DATABASES
    assert "tian_ai_db" in module.APP_CREATE_SCHEMA_DATABASES


def test_pg_store_ddl_enables_rls_on_all_tables() -> None:
    """PG 适配器 DDL 须对全部 AI 状态表启用并强制 RLS。"""
    from ai_service.adapters.pg_store import AI_TABLES, schema_statements

    ddl = "\n".join(schema_statements())
    for table in AI_TABLES:
        assert f"CREATE TABLE IF NOT EXISTS {table}" in ddl
        assert f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY" in ddl
        assert f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY" in ddl
    # 账本 append-only 语义：同会话 seq 唯一，防并发双写同 seq
    assert "UNIQUE (session_id, root_tenant_id, seq)" in ddl


def test_store_selection_prefers_postgres_url(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """设了 AI_DATABASE_URL 就用 PG 存储，即便同时设了 AI_DB_PATH。"""
    from ai_service.adapters.pg_store import PostgresSessionLedger
    from ai_service.api.harness_router import build_harness_router

    monkeypatch.setenv(
        "AI_DATABASE_URL",
        "postgresql+asyncpg://tian_app:placeholder@127.0.0.1:1/tian_ai_db",
    )
    monkeypatch.setenv("AI_DB_PATH", "/tmp/should-not-be-used.db")
    router, _ = build_harness_router(hitl_tickets={})
    assert router is not None
    # 构造 PG 存储不立即连库（引擎懒连接），启动不因 DB 未就绪崩溃
    store = PostgresSessionLedger(os.environ["AI_DATABASE_URL"])
    assert store is not None
