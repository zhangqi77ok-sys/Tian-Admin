"""P0：应用服务必须以非超级用户角色连库，RLS 才真正生效。

此前 Compose 里 iam/iot/form/workflow/模拟器全部以 POSTGRES_USER
（初始化超级用户）连库，超级用户无条件绕过 RLS，第十七轮的
FORCE + fail-closed 策略对真实部署连接不生效。本轮要求：
迁移器以属主直连 PostgreSQL 并幂等创建应用角色与 PgBouncer
auth_query 查询角色，应用服务改用应用角色，PgBouncer 只认
auth_query 查到的应用角色、属主不能经 PgBouncer 登录。
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

REPO = Path(__file__).resolve().parents[1]


def _compose() -> dict[str, Any]:
    return yaml.safe_load((REPO / "docker-compose.yml").read_text(encoding="utf-8"))


def _load_migrate_all() -> Any:
    spec = importlib.util.spec_from_file_location(
        "ehs_migrate_all_app_role", REPO / "scripts" / "migrate_all.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["ehs_migrate_all_app_role"] = module
    spec.loader.exec_module(module)
    return module


def test_compose_app_services_use_app_role_not_superuser() -> None:
    services = _compose()["services"]
    app_urls = {
        "iam-service": "IAM_DATABASE_URL",
        "iot-service": "IOT_DATABASE_URL",
        "form-service": "FORM_DATABASE_URL",
        "workflow-service": "WORKFLOW_DATABASE_URL",
        "iot-simulator": "IOT_DATABASE_URL",
    }
    for service, env_name in app_urls.items():
        url = services[service]["environment"][env_name]
        assert "${APP_DB_USER:-tian_app}" in url, service
        assert "${APP_DB_PASSWORD:?" in url, service
        assert "POSTGRES_USER" not in url, service
        assert "POSTGRES_PASSWORD" not in url, service

    # 迁移器是唯一以属主连接的服务，且直连 PostgreSQL 不经 PgBouncer，
    # 否则属主口令会经连接池暴露、DDL 也受事务池限制。
    migrator = services["db-migrator"]["environment"]
    assert "${POSTGRES_USER:-ehs}" in migrator["IAM_DATABASE_URL"]
    assert "@postgres:5432/" in migrator["IAM_DATABASE_URL"]
    assert "${APP_DB_PASSWORD:?" in migrator["APP_DB_PASSWORD"]
    assert "${PGBOUNCER_AUTH_PASSWORD:?" in migrator["PGBOUNCER_AUTH_PASSWORD"]

    # 应用服务必须等迁移器完成（角色与授权就绪）后才启动。
    for service in ("iam-service", "iot-service", "form-service", "workflow-service"):
        depends = services[service]["depends_on"]
        assert depends["db-migrator"]["condition"] == "service_completed_successfully", service


def test_pgbouncer_uses_auth_query_with_dedicated_lookup_role() -> None:
    pgbouncer = _compose()["services"]["pgbouncer"]["environment"]
    assert pgbouncer["DB_USER"] == "${PGBOUNCER_AUTH_USER:-pgbouncer_auth}"
    assert "${PGBOUNCER_AUTH_PASSWORD:?" in pgbouncer["DB_PASSWORD"]
    assert "POSTGRES_PASSWORD" not in pgbouncer["DB_PASSWORD"]
    assert pgbouncer["AUTH_USER"] == "${PGBOUNCER_AUTH_USER:-pgbouncer_auth}"
    assert "pgbouncer_get_auth" in pgbouncer["AUTH_QUERY"]
    assert pgbouncer["AUTH_DBNAME"] == "postgres"
    assert pgbouncer["AUTH_TYPE"] == "scram-sha-256"
    assert pgbouncer["POOL_MODE"] == "transaction"


def test_env_example_documents_app_and_auth_passwords() -> None:
    env_example = (REPO / ".env.example").read_text(encoding="utf-8")
    for name in ("APP_DB_USER=", "APP_DB_PASSWORD=", "PGBOUNCER_AUTH_USER=", "PGBOUNCER_AUTH_PASSWORD="):
        assert name in env_example


def test_provision_statements_create_least_privilege_roles() -> None:
    migrate_all = _load_migrate_all()
    statements = "\n".join(
        migrate_all.app_role_statements(
            app_user="tian_app",
            app_password="app-secret-value",
            auth_user="pgbouncer_auth",
            auth_password="auth-secret-value",
            database="ehs_iam_catalog_db",
            owner_user="ehs",
        )
        + migrate_all.auth_function_statements(
            app_user="tian_app",
            auth_user="pgbouncer_auth",
        )
    ).lower()
    # 应用角色与查询角色都不能是超级用户、不能绕过 RLS、不能建库/建角色。
    assert statements.count("nosuperuser") >= 2
    assert statements.count("nobypassrls") >= 2
    assert statements.count("nocreatedb") >= 2
    assert statements.count("nocreaterole") >= 2
    # 只给 DML 与序列权限，不给属主级权限；未来迁移新建表靠默认权限覆盖。
    assert "grant select, insert, update, delete on all tables in schema public" in statements
    assert "grant usage, select, update on all sequences in schema public" in statements
    assert "alter default privileges" in statements
    assert "grant all" not in statements
    # auth_query 函数只允许查询应用角色的口令哈希，且只有查询角色可执行。
    assert "pgbouncer_get_auth" in statements
    assert "security definer" in statements
    assert "revoke all on function" in statements
    assert "from public" in statements


def test_provision_rejects_weak_or_shared_passwords(monkeypatch: pytest.MonkeyPatch) -> None:
    migrate_all = _load_migrate_all()
    monkeypatch.delenv("TIAN_ALLOW_DEV_SECRETS", raising=False)
    with pytest.raises(RuntimeError):
        migrate_all.validate_app_role_passwords(
            app_password="CHANGE_ME_replace",
            auth_password="auth-secret-value",
            owner_password="owner-secret-value",
        )
    with pytest.raises(RuntimeError):
        migrate_all.validate_app_role_passwords(
            app_password="same-secret-value",
            auth_password="same-secret-value",
            owner_password="owner-secret-value",
        )
    with pytest.raises(RuntimeError):
        migrate_all.validate_app_role_passwords(
            app_password="owner-secret-value",
            auth_password="auth-secret-value",
            owner_password="owner-secret-value",
        )
