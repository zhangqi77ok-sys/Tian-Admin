"""P1 回归测试：连接池参数必须统一口径且与 PgBouncer 池大小对齐。

修复前各服务各写一份：IAM 无池参数（默认 5+10、无 pre_ping、无回收），
IoT 25+35=60 超过 PgBouncer 每库 default_pool_size=40，多出的连接
只会在连接池里排队等超时；form/workflow 在 Compose 里绕过 PgBouncer
直连 PostgreSQL。修复后统一走 SDK 的 pool_kwargs 组件：单进程上限
20（两副本恰好填满每库 40）、pre_ping、回收、快速失败超时，
环境变量可调但非法值启动期拒绝。
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from iam_service.database import IAMDatabase

ROOT = Path(__file__).resolve().parents[1]


def test_pool_kwargs_defaults_align_with_pgbouncer() -> None:
    from tian_auth_sdk.pool import pool_kwargs

    kwargs = pool_kwargs("postgresql+asyncpg://u:p@pgbouncer:5432/db")
    assert kwargs["pool_pre_ping"] is True
    assert kwargs["pool_size"] + kwargs["max_overflow"] <= 20
    assert 0 < kwargs["pool_timeout"] <= 10
    assert kwargs["pool_recycle"] > 0
    # SQLite 不接受 QueuePool 参数，必须返回空。
    assert pool_kwargs("sqlite+aiosqlite:///:memory:") == {}


def test_pool_kwargs_env_override_and_validation(monkeypatch) -> None:
    from tian_auth_sdk.pool import pool_kwargs

    monkeypatch.setenv("DB_POOL_SIZE", "4")
    monkeypatch.setenv("DB_POOL_MAX_OVERFLOW", "6")
    kwargs = pool_kwargs("postgresql+asyncpg://u:p@pgbouncer:5432/db")
    assert kwargs["pool_size"] == 4
    assert kwargs["max_overflow"] == 6

    monkeypatch.setenv("DB_POOL_SIZE", "not-a-number")
    with pytest.raises(ValueError):
        pool_kwargs("postgresql+asyncpg://u:p@pgbouncer:5432/db")

    monkeypatch.setenv("DB_POOL_SIZE", "0")
    with pytest.raises(ValueError):
        pool_kwargs("postgresql+asyncpg://u:p@pgbouncer:5432/db")


async def test_iam_engine_uses_unified_pool() -> None:
    db = IAMDatabase.from_url("postgresql+asyncpg://u:p@pgbouncer:5432/db")
    try:
        pool = db.engine.pool
        assert pool.size() == 10
        assert pool._max_overflow == 10
        assert pool._pre_ping is True
        assert pool._recycle == 1800
        assert pool._timeout == 10
    finally:
        await db.dispose()


def test_all_services_use_unified_pool_and_pgbouncer() -> None:
    sources = [
        "services/iam-service/src/iam_service/database.py",
        "services/form-service/src/form_service/main.py",
        "services/workflow-service/src/workflow_service/main.py",
        "services/iot-service/src/iot_service/main.py",
        "libs/tian-kernel/src/tian_kernel/storage_router.py",
        "libs/tian-auth-sdk/src/tian_auth_sdk/sharding.py",
    ]
    for rel in sources:
        text = (ROOT / rel).read_text(encoding="utf-8")
        assert "pool_kwargs" in text, f"{rel} 未接统一连接池组件"

    compose = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    for svc, var in [
        ("form-service", "FORM_DATABASE_URL"),
        ("workflow-service", "WORKFLOW_DATABASE_URL"),
        ("iam-service", "IAM_DATABASE_URL"),
        ("iot-service", "IOT_DATABASE_URL"),
    ]:
        url = compose["services"][svc]["environment"][var]
        assert "@pgbouncer:5432/" in url, f"{svc} 未走 PgBouncer: {url}"
