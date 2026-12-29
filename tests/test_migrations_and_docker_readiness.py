"""Automated tests for IAM ORM <-> Alembic PG16 parity, migrate_all.py, ASGI factory, and Docker readiness."""

from __future__ import annotations

import importlib.util
import io
import sys
from pathlib import Path
from typing import Any

import httpx
import pytest
from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
from iam_service.asgi import create_production_app as create_iam_prod_app
from iam_service.models import IAMBase
from sqlalchemy import create_engine, inspect

REPO_ROOT = Path(__file__).resolve().parent.parent
IAM_DIR = REPO_ROOT / "services" / "iam-service"


def _load_migrate_all() -> Any:
    script_path = REPO_ROOT / "scripts" / "migrate_all.py"
    spec = importlib.util.spec_from_file_location("ehs_migrate_all", script_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["ehs_migrate_all"] = mod
    spec.loader.exec_module(mod)
    return mod


_migrate_all = _load_migrate_all()


def _make_alembic_cfg(
    service_dir: Path, db_url: str, *, output_buf: io.StringIO | None = None
) -> AlembicConfig:
    cfg = AlembicConfig(str(service_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(service_dir / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    cfg.attributes["database_url"] = db_url
    cfg.attributes["url"] = db_url
    if output_buf is not None:
        cfg.output_buffer = output_buf
    return cfg


def test_iam_alembic_orm_parity_and_pg16_ddl(tmp_path: Path) -> None:
    """IAM Alembic upgrade head matches every SQLAlchemy ORM table & column, and PG16 DDL is valid."""
    db_file = tmp_path / "iam_parity.db"
    sqlite_url = f"sqlite+aiosqlite:///{db_file.as_posix()}"

    cfg = _make_alembic_cfg(IAM_DIR, sqlite_url)
    alembic_command.upgrade(cfg, "head")

    sync_engine = create_engine(f"sqlite:///{db_file.as_posix()}")
    try:
        insp = inspect(sync_engine)
        migrated_tables = set(insp.get_table_names()) - {"alembic_version"}
        orm_tables = set(IAMBase.metadata.tables.keys())
        assert migrated_tables == orm_tables

        for table_name, table in IAMBase.metadata.tables.items():
            migrated_cols = {c["name"] for c in insp.get_columns(table_name)}
            orm_cols = {c.name for c in table.columns}
            assert migrated_cols == orm_cols, f"Column drift in IAM table '{table_name}'"
    finally:
        sync_engine.dispose()

    sql_buf = io.StringIO()
    pg_cfg = _make_alembic_cfg(
        IAM_DIR,
        "postgresql+psycopg://ehs:pass@localhost:5432/ehs_iam_catalog_db",
        output_buf=sql_buf,
    )
    alembic_command.upgrade(pg_cfg, "head", sql=True)
    pg_sql = sql_buf.getvalue()
    assert "CREATE EXTENSION IF NOT EXISTS ltree" in pg_sql
    assert "text2ltree(" in pg_sql
    assert "trg_iam_audit_logs_immutable" in pg_sql
    for table_name in IAMBase.metadata.tables:
        assert table_name in pg_sql


async def test_migrate_all_parsers_advisory_lock_dry_run_and_sqlite_bootstrap(tmp_path: Path) -> None:
    """scripts/migrate_all.py parses URLs, computes 64-bit lock keys, and migrates IAM SQLite cleanly."""
    json_shards = _migrate_all.parse_shard_urls(
        '{"shard_01": "postgresql+asyncpg://u:p@h:5432/s1", "shard_02": "postgresql+asyncpg://u:p@h:5432/s2"}'
    )
    assert json_shards == {
        "shard_01": "postgresql+asyncpg://u:p@h:5432/s1",
        "shard_02": "postgresql+asyncpg://u:p@h:5432/s2",
    }

    with pytest.raises(ValueError):
        _migrate_all.parse_shard_urls("invalid-no-equals")

    k1 = _migrate_all.advisory_lock_key("tian:migrate:iam-service")
    k2 = _migrate_all.advisory_lock_key("tian:migrate:iam-service")
    k3 = _migrate_all.advisory_lock_key("ehs:migrate:other")
    assert k1 == k2 and k1 != k3
    assert -(1 << 63) <= k1 < (1 << 63)

    iam_url = f"sqlite+aiosqlite:///{(tmp_path / 'iam.db').as_posix()}"
    dry_summary = await _migrate_all.run_migrations(iam_url=iam_url, dry_run=True, seed_demo=False)
    assert dry_summary.dry_run is True
    assert not dry_summary.failed_targets

    summary = await _migrate_all.run_migrations(iam_url=iam_url, dry_run=False, seed_demo=True)
    assert not summary.failed_targets
    assert summary.seeded is True
    assert "iam-service" in summary.migrated_targets


async def test_production_asgi_entrypoint_boots_and_serves_health(monkeypatch: pytest.MonkeyPatch) -> None:
    """iam_service.asgi boots cleanly and exposes /healthz."""
    monkeypatch.delenv("IAM_DATABASE_URL", raising=False)
    iam_app = create_iam_prod_app()
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=iam_app),
            base_url="http://iam.prod",
        ) as iam_client:
            r_iam = await iam_client.get("/healthz")
            assert r_iam.status_code == 200
            assert r_iam.json()["status"] == "ok"
    finally:
        await iam_app.state.db.dispose()


def test_docker_and_nginx_production_configs_present() -> None:
    """Verify Dockerfiles, nginx.conf, and docker-compose.yml contain required production directives."""
    nginx_conf = (REPO_ROOT / "web" / "nginx.conf").read_text(encoding="utf-8")
    assert "gzip_static on" in nginx_conf
    assert "X-Internal-Context" in nginx_conf
    assert "traceparent" in nginx_conf
    assert "X-Trace-Id" in nginx_conf
    assert "immutable" in nginx_conf
    assert "/healthz" in nginx_conf
    assert "/hazard-api/" not in nginx_conf
    assert "location /form-v2-api/" not in nginx_conf
    assert "location /workflow-v2-api/" not in nginx_conf
    assert "location /s3/" in nginx_conf

    compose_yaml = (REPO_ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    for required in (
        "db-migrator",
        "service_completed_successfully",
        "iam_service.asgi:app",
        "Dockerfile.backend",
        "context: ./web",
    ):
        assert required in compose_yaml
    assert "hazard-service" not in compose_yaml
    assert "ehs_shard_01" not in compose_yaml

    assert (REPO_ROOT / "Dockerfile.backend").is_file()
    assert (REPO_ROOT / "web" / "Dockerfile").is_file()
    assert (REPO_ROOT / "docs" / "db_migration_strategy.md").is_file()
    assert (REPO_ROOT / "web" / "PERFORMANCE.md").is_file()
