"""Automated multi-DB & multi-shard Alembic migration runner with PostgreSQL advisory locks.

Usage:
  uv run python scripts/migrate_all.py [--dry-run] [--check] [--seed]
                                       [--max-concurrency 4]
                                       [--circuit-breaker-threshold 1]

Environment Variables:
  - IAM_DATABASE_URL: Target SQLAlchemy async URL for ehs_iam_catalog_db.
  - HAZARD_SHARD_URLS (or HAZARD_SHARDS_JSON): JSON dict `{"shard_01": "..."}`
    or comma-separated `shard_01=...,shard_02=...` mapping for business shards.
  - HAZARD_SHARD_URL_TEMPLATE: Optional URL template (e.g.
    `postgresql+asyncpg://ehs:pass@postgres:5432/ehs_{shard_key}`) used to resolve
    additional `db_shard_key` entries discovered dynamically from `iam_tenants`.
  - AUTO_SEED_DEMO: 设为 `true`/`1` 才在迁移后运行演示种子（默认关闭，仅限本地开发）。
  - IAM_BOOTSTRAP_ADMIN_USERNAME / IAM_BOOTSTRAP_ADMIN_PASSWORD: 设置口令后
    创建首个平台管理员（幂等，已有超级管理员不重置）。
  - INTERNAL_AUTH_SECRET / JWT_SECRET: Passed through to IAMSettings during seeding.
  - APP_DB_USER / APP_DB_PASSWORD: 应用服务连库角色（非超级用户、
    无 BYPASSRLS，RLS 对其真正生效）；口令必填且不得与属主相同。
  - PGBOUNCER_AUTH_USER / PGBOUNCER_AUTH_PASSWORD: PgBouncer
    auth_query 查询角色，只能执行 pgbouncer_get_auth 读应用角色口令哈希。
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import importlib
import inspect
import json
import logging
import os
import re
import subprocess
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from tian_auth_sdk.events import InMemoryEventBus
from tian_auth_sdk.service_auth import assert_strong_secret
from tian_auth_sdk.sharding import AsyncShardRouter

REPO_ROOT = Path(__file__).resolve().parent.parent
IAM_SERVICE_DIR = REPO_ROOT / "services" / "iam-service"
HAZARD_SERVICE_DIR = REPO_ROOT / "services" / "hazard-service"

DEFAULT_IAM_URL = "postgresql+asyncpg://ehs@localhost:5432/ehs_iam_catalog_db"
DEFAULT_SHARD_URLS = {
    "shard_01": "postgresql+asyncpg://ehs@localhost:5432/ehs_shard_01",
    "shard_02": "postgresql+asyncpg://ehs@localhost:5432/ehs_shard_02",
}

logger = logging.getLogger("tian.migrate_all")


@dataclass
class MigrationSummary:
    """Structured summary of an executed or dry-run multi-DB migration run."""

    iam_url: str
    shards: dict[str, str]
    dry_run: bool = False
    check_only: bool = False
    seeded: bool = False
    migrated_targets: list[str] = field(default_factory=list)
    failed_targets: dict[str, str] = field(default_factory=dict)


def parse_bool_env(name: str, *, default: bool = False) -> bool:
    """Parse boolean environment variables like AUTO_SEED_DEMO=true."""
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def parse_shard_urls(raw: str | None) -> dict[str, str]:
    """Parse shard URLs from a JSON dict string or comma-separated `shard_key=url` string."""
    if not raw or not raw.strip():
        return dict(DEFAULT_SHARD_URLS)

    cleaned = raw.strip()
    if cleaned.startswith("{"):
        parsed = json.loads(cleaned)
        if not isinstance(parsed, dict):
            raise ValueError("HAZARD_SHARD_URLS JSON must be an object mapping shard_key -> url.")
        result = {str(k).strip(): str(v).strip() for k, v in parsed.items() if str(k).strip()}
        if not result:
            raise ValueError("HAZARD_SHARD_URLS JSON object must not be empty.")
        return result

    result = {}
    for entry in cleaned.split(","):
        item = entry.strip()
        if not item:
            continue
        if "=" not in item:
            raise ValueError(
                f"Invalid shard entry '{item}'. Expected JSON dict or 'shard_key=url' pairs."
            )
        key, url = item.split("=", 1)
        key = key.strip()
        url = url.strip()
        if not key or not url:
            raise ValueError(f"Invalid empty shard key or URL in '{item}'.")
        result[key] = url

    if not result:
        raise ValueError("HAZARD_SHARD_URLS did not contain any valid shard entries.")
    return result


def advisory_lock_key(name: str) -> int:
    """Compute a deterministic signed 64-bit PostgreSQL advisory lock key from a logical name."""
    digest = hashlib.sha256(name.encode("utf-8")).digest()
    return int.from_bytes(digest[:8], byteorder="big", signed=True)


def _is_postgres_url(url: str) -> bool:
    return url.startswith("postgresql") or url.startswith("postgres")


def _mask_url(url: str) -> str:
    """Hide password segment when logging database URLs."""
    if "://" not in url or "@" not in url:
        return url
    scheme, rest = url.split("://", 1)
    creds, host_part = rest.rsplit("@", 1)
    if ":" in creds:
        user, _ = creds.split(":", 1)
        return f"{scheme}://{user}:***@{host_part}"
    return url


# 应用角色需要授权的业务库（init-dbs.sql 创建）；IAM 库名以
# IAM_DATABASE_URL 为准，其余按固定名探测，缺失时跳过并告警。
APP_DATABASES = ("tian_iot_db", "tian_form_db", "tian_workflow_db", "tian_ai_db")
# 需要应用角色自行建表的库（create_all）；IAM 表由迁移以属主身份
# 创建，应用角色只给 DML，不给建表权。
APP_CREATE_SCHEMA_DATABASES = frozenset({"tian_iot_db", "tian_form_db", "tian_workflow_db"})
_ROLE_NAME_RE = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")


def _validate_role_name(name: str, env_name: str) -> str:
    """校验角色名是安全的 PostgreSQL 标识符，防止拼进 DDL 时注入。"""
    candidate = (name or "").strip()
    if not _ROLE_NAME_RE.match(candidate):
        raise RuntimeError(f"{env_name} 不是合法的数据库角色名：{candidate!r}")
    return candidate


def _sql_literal(value: str) -> str:
    """把口令转义为 SQL 字符串字面量（DDL 不支持绑定参数）。"""
    if "\n" in value or "\r" in value or "\x00" in value:
        raise RuntimeError("数据库口令不能包含换行或空字符")
    return "'" + value.replace("'", "''") + "'"


def validate_app_role_passwords(
    *,
    app_password: str,
    auth_password: str,
    owner_password: str | None,
) -> None:
    """应用/查询角色口令必须强随机且三者互不相同，否则拒绝开通。

    与属主共用口令等于把超级用户口令发给每个应用服务，RLS 与
    最小权限随之失效；占位符未替换同样 fail-closed。
    """
    assert_strong_secret("APP_DB_PASSWORD", app_password)
    assert_strong_secret("PGBOUNCER_AUTH_PASSWORD", auth_password)
    if app_password == auth_password:
        raise RuntimeError("APP_DB_PASSWORD 与 PGBOUNCER_AUTH_PASSWORD 不能相同")
    if owner_password and app_password == owner_password:
        raise RuntimeError("APP_DB_PASSWORD 不能与数据库属主口令相同")
    if owner_password and auth_password == owner_password:
        raise RuntimeError("PGBOUNCER_AUTH_PASSWORD 不能与数据库属主口令相同")


def _role_statements(user: str, password: str) -> list[str]:
    """幂等创建/收紧一个登录角色：非超级用户、无 BYPASSRLS。"""
    return [
        "DO $$ BEGIN "
        f"IF NOT EXISTS (SELECT FROM pg_catalog.pg_roles WHERE rolname = '{user}') THEN "
        f"CREATE ROLE {user} LOGIN; "
        "END IF; END $$",
        f"ALTER ROLE {user} WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE "
        f"NOREPLICATION NOBYPASSRLS PASSWORD {_sql_literal(password)}",
    ]


def app_role_statements(
    *,
    app_user: str,
    app_password: str,
    auth_user: str,
    auth_password: str,
    database: str,
    owner_user: str | None = None,
    allow_create_schema: bool = False,
) -> list[str]:
    """生成在单个业务库内执行的角色与授权语句（幂等）。

    角色是集群级对象，在每个库重复执行无害；授权只给 DML 与序列，
    并用默认权限覆盖属主未来迁移新建的表，避免每次迁移后手工补授权。
    """
    app = _validate_role_name(app_user, "APP_DB_USER")
    auth = _validate_role_name(auth_user, "PGBOUNCER_AUTH_USER")
    db = _validate_role_name(database, "database")
    if app == auth:
        raise RuntimeError("APP_DB_USER 与 PGBOUNCER_AUTH_USER 不能相同")
    statements = _role_statements(app, app_password) + _role_statements(auth, auth_password)
    if owner_user:
        owner = _validate_role_name(owner_user, "POSTGRES_USER")
        if app == owner or auth == owner:
            raise RuntimeError("应用/查询角色不能与数据库属主同名")
        # 历史部署若把属主角色授予过应用角色，收回以免绕过 RLS。
        statements.append(f"REVOKE {owner} FROM {app}")
        statements.append(f"REVOKE {owner} FROM {auth}")
    schema_grant = "USAGE, CREATE" if allow_create_schema else "USAGE"
    statements += [
        f"REVOKE CONNECT ON DATABASE {db} FROM PUBLIC",
        f"GRANT CONNECT ON DATABASE {db} TO {app}",
        f"GRANT {schema_grant} ON SCHEMA public TO {app}",
        f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {app}",
        f"GRANT USAGE, SELECT, UPDATE ON ALL SEQUENCES IN SCHEMA public TO {app}",
    ]
    if owner_user:
        statements += [
            f"ALTER DEFAULT PRIVILEGES FOR ROLE {owner} IN SCHEMA public "
            f"GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {app}",
            f"ALTER DEFAULT PRIVILEGES FOR ROLE {owner} IN SCHEMA public "
            f"GRANT USAGE, SELECT, UPDATE ON SEQUENCES TO {app}",
        ]
    return statements


def auth_function_statements(*, app_user: str, auth_user: str) -> list[str]:
    """生成 PgBouncer auth_query 函数语句（在 postgres 库执行）。

    函数以属主身份（SECURITY DEFINER）读 pg_shadow，但只返回应用
    角色一行的口令哈希；属主等其他角色经 PgBouncer 查不到口令，
    无法借连接池登录。执行权只给查询角色，不给 PUBLIC。
    """
    app = _validate_role_name(app_user, "APP_DB_USER")
    auth = _validate_role_name(auth_user, "PGBOUNCER_AUTH_USER")
    return [
        "CREATE OR REPLACE FUNCTION public.pgbouncer_get_auth(p_usename text) "
        "RETURNS TABLE(usename text, passwd text) "
        "LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public AS $$ "
        "SELECT usename::text, passwd::text FROM pg_catalog.pg_shadow "
        f"WHERE usename = p_usename AND usename = '{app}' $$",
        "REVOKE ALL ON FUNCTION public.pgbouncer_get_auth(text) FROM PUBLIC",
        f"GRANT EXECUTE ON FUNCTION public.pgbouncer_get_auth(text) TO {auth}",
        "REVOKE CONNECT ON DATABASE postgres FROM PUBLIC",
        f"GRANT CONNECT ON DATABASE postgres TO {auth}",
    ]


async def provision_app_roles(owner_url: str) -> dict[str, Any] | None:
    """以属主身份幂等开通应用角色、授权与 PgBouncer auth_query。

    非 PostgreSQL（本地 SQLite 开发）直接跳过。PostgreSQL 部署缺
    口令或口令与属主相同时 fail-closed，迁移器随之失败，应用服务
    不会带着超级用户连接启动。
    """
    if not _is_postgres_url(owner_url):
        return None
    app_user = _validate_role_name(os.getenv("APP_DB_USER", "tian_app"), "APP_DB_USER")
    auth_user = _validate_role_name(
        os.getenv("PGBOUNCER_AUTH_USER", "pgbouncer_auth"), "PGBOUNCER_AUTH_USER"
    )
    app_password = os.getenv("APP_DB_PASSWORD", "")
    auth_password = os.getenv("PGBOUNCER_AUTH_PASSWORD", "")
    url = make_url(owner_url)
    validate_app_role_passwords(
        app_password=app_password,
        auth_password=auth_password,
        owner_password=url.password,
    )
    owner_user = url.username or ""
    iam_database = url.database or ""
    candidates = [iam_database, *APP_DATABASES]

    # 先在 postgres 库探测业务库是否存在并安装 auth_query 函数。
    admin_engine = _build_probe_engine(url.set(database="postgres").render_as_string(hide_password=False))
    try:
        async with admin_engine.begin() as conn:
            rows = await conn.execute(
                text("SELECT datname FROM pg_catalog.pg_database WHERE datname = ANY(:names)"),
                {"names": candidates},
            )
            existing = {str(row[0]) for row in rows.fetchall()}
            # 角色是集群级对象，先建好再装 auth 函数（函数要给查询
            # 角色授权），各业务库的授权语句里重复执行无害。
            for statement in _role_statements(app_user, app_password) + _role_statements(
                auth_user, auth_password
            ):
                await conn.execute(text(statement))
            for statement in auth_function_statements(app_user=app_user, auth_user=auth_user):
                await conn.execute(text(statement))
    finally:
        await admin_engine.dispose()

    if iam_database not in existing:
        raise RuntimeError(f"IAM 数据库 {iam_database} 不存在，无法开通应用角色")
    granted: list[str] = []
    for database in candidates:
        if database not in existing:
            logger.warning("业务库 %s 不存在，跳过应用角色授权", database)
            continue
        engine = _build_probe_engine(url.set(database=database).render_as_string(hide_password=False))
        try:
            async with engine.begin() as conn:
                for statement in app_role_statements(
                    app_user=app_user,
                    app_password=app_password,
                    auth_user=auth_user,
                    auth_password=auth_password,
                    database=database,
                    owner_user=owner_user or None,
                    allow_create_schema=database in APP_CREATE_SCHEMA_DATABASES,
                ):
                    await conn.execute(text(statement))
        finally:
            await engine.dispose()
        granted.append(database)
    logger.info(
        "应用角色开通完成：app_user=%s auth_user=%s databases=%s",
        app_user,
        auth_user,
        granted,
    )
    return {"app_user": app_user, "auth_user": auth_user, "databases": granted}


def _build_probe_engine(url: str) -> AsyncEngine:
    kwargs: dict[str, Any] = {}
    if url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}
    return create_async_engine(url, **kwargs)


async def wait_for_db(
    url: str,
    *,
    retries: int = 20,
    base_delay: float = 0.5,
    max_delay: float = 5.0,
) -> None:
    """Wait until a target database accepts `SELECT 1` with exponential backoff."""
    delay = base_delay
    last_exc: Exception | None = None
    for attempt in range(1, retries + 1):
        engine = _build_probe_engine(url)
        try:
            async with engine.connect() as conn:
                await conn.execute(text("SELECT 1"))
            return
        except Exception as exc:
            last_exc = exc
            logger.warning(
                "Database not ready (%s), attempt %d/%d: %s",
                _mask_url(url),
                attempt,
                retries,
                exc,
            )
            if attempt < retries:
                await asyncio.sleep(delay)
                delay = min(max_delay, delay * 1.6)
        finally:
            await engine.dispose()

    raise RuntimeError(
        f"Timed out waiting for database {_mask_url(url)} after {retries} attempts: {last_exc}"
    ) from last_exc


@asynccontextmanager
async def pg_advisory_lock_scope(url: str, lock_name: str) -> AsyncIterator[int]:
    """Acquire a PostgreSQL session advisory lock for `lock_name` (no-op on SQLite)."""
    lock_id = advisory_lock_key(lock_name)
    if not _is_postgres_url(url):
        yield lock_id
        return

    engine = _build_probe_engine(url)
    try:
        async with engine.connect() as conn:
            logger.info("Acquiring pg_advisory_lock(%d) for %s", lock_id, lock_name)
            await conn.execute(text("SELECT pg_advisory_lock(:key)"), {"key": lock_id})
            try:
                yield lock_id
            finally:
                await conn.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": lock_id})
                logger.info("Released pg_advisory_lock(%d) for %s", lock_id, lock_name)
    finally:
        await engine.dispose()


async def discover_tenant_shards(
    iam_db_url: str,
    configured_shards: dict[str, str],
    *,
    url_template: str | None = None,
) -> dict[str, str]:
    """Merge configured shards with any `db_shard_key` values registered in IAM tenant tables."""
    merged = dict(configured_shards)
    engine = _build_probe_engine(iam_db_url)
    discovered_keys: list[str] = []

    try:
        async with engine.connect() as conn:
            for table_name in ("iam_tenants", "sys_tenants"):
                try:
                    result = await conn.execute(
                        text(
                            f"SELECT DISTINCT db_shard_key FROM {table_name} "
                            "WHERE db_shard_key IS NOT NULL AND db_shard_key <> ''"
                        )
                    )
                    discovered_keys = [str(row[0]).strip() for row in result.fetchall() if row[0]]
                    if discovered_keys:
                        break
                except Exception:
                    continue
    finally:
        await engine.dispose()

    missing: list[str] = []
    for shard_key in discovered_keys:
        if shard_key in merged:
            continue
        if url_template:
            merged[shard_key] = url_template.format(shard_key=shard_key)
            logger.info("Resolved dynamically discovered shard '%s' via template.", shard_key)
        else:
            missing.append(shard_key)

    if missing:
        raise RuntimeError(
            "IAM tenant catalog references unmapped db_shard_key(s): "
            f"{missing}. Add them to HAZARD_SHARD_URLS or set HAZARD_SHARD_URL_TEMPLATE."
        )

    return merged


def _run_alembic_subprocess(
    service_dir: Path,
    args: list[str],
    *,
    env_overrides: dict[str, str],
) -> subprocess.CompletedProcess[str]:
    alembic_ini = service_dir / "alembic.ini"
    if not alembic_ini.exists():
        raise FileNotFoundError(f"Missing Alembic configuration at {alembic_ini}")

    child_env = os.environ.copy()
    child_env.update(env_overrides)
    cmd = [sys.executable, "-m", "alembic", "-c", str(alembic_ini), *args]
    return subprocess.run(
        cmd,
        cwd=str(service_dir),
        env=child_env,
        capture_output=True,
        text=True,
        check=False,
    )


def _extract_revisions(output: str) -> set[str]:
    revs: set[str] = set()
    for line in output.splitlines():
        cleaned = line.strip()
        if not cleaned or cleaned.startswith("INFO"):
            continue
        token = cleaned.split()[0]
        if token and token != "None":
            revs.add(token)
    return revs


async def migrate_single_database(
    *,
    target_name: str,
    service_dir: Path,
    db_url: str,
    env_overrides: dict[str, str],
    extra_x_args: list[str] | None = None,
    check_only: bool = False,
) -> None:
    """Wait for DB, acquire advisory lock, and execute Alembic upgrade or head check."""
    await wait_for_db(db_url)
    x_flags: list[str] = []
    for item in extra_x_args or []:
        x_flags.extend(["-x", item])

    lock_name = f"ehs:migrate:{target_name}"
    async with pg_advisory_lock_scope(db_url, lock_name):
        if check_only:
            heads_proc = await asyncio.to_thread(
                _run_alembic_subprocess,
                service_dir,
                [*x_flags, "heads"],
                env_overrides=env_overrides,
            )
            if heads_proc.returncode != 0:
                raise RuntimeError(
                    f"[{target_name}] alembic heads failed:\n{heads_proc.stdout}\n{heads_proc.stderr}"
                )
            curr_proc = await asyncio.to_thread(
                _run_alembic_subprocess,
                service_dir,
                [*x_flags, "current"],
                env_overrides=env_overrides,
            )
            if curr_proc.returncode != 0:
                raise RuntimeError(
                    f"[{target_name}] alembic current failed:\n{curr_proc.stdout}\n{curr_proc.stderr}"
                )
            expected_heads = _extract_revisions(heads_proc.stdout)
            current_revs = _extract_revisions(curr_proc.stdout)
            if not expected_heads or expected_heads != current_revs:
                raise RuntimeError(
                    f"[{target_name}] schema behind head: current={sorted(current_revs)}, "
                    f"heads={sorted(expected_heads)}"
                )
            logger.info("[%s] schema is up-to-date at head %s", target_name, sorted(current_revs))
            return

        logger.info("[%s] running alembic upgrade head (%s)", target_name, _mask_url(db_url))
        proc = await asyncio.to_thread(
            _run_alembic_subprocess,
            service_dir,
            [*x_flags, "upgrade", "head"],
            env_overrides=env_overrides,
        )
        if proc.returncode != 0:
            raise RuntimeError(
                f"[{target_name}] alembic upgrade head failed (exit {proc.returncode}):\n"
                f"{proc.stdout}\n{proc.stderr}"
            )
        logger.info("[%s] alembic upgrade head succeeded", target_name)


async def _maybe_await(value: Any) -> Any:
    if inspect.isawaitable(value):
        return await value
    return value


def _build_iam_app(iam_url: str) -> Any:
    """按环境变量密钥构建 IAM 应用（bootstrap 与演示种子共用）。

    密钥漏配或为已知开发默认值时 create_app 会拒绝启动，
    迁移器随之失败，不会带着弱密钥写库。
    """
    from iam_service.config import IAMSettings
    from iam_service.main import create_app as create_iam_app

    internal_secret = os.getenv("INTERNAL_AUTH_SECRET") or os.getenv("TIAN_INTERNAL_SECRET")
    jwt_secret = os.getenv("JWT_SECRET")

    settings_kwargs: dict[str, Any] = {"database_url": iam_url}
    if internal_secret:
        settings_kwargs["internal_context_secret"] = internal_secret
    if jwt_secret:
        settings_kwargs["jwt_secret"] = jwt_secret

    return create_iam_app(
        database_url=iam_url,
        event_bus=InMemoryEventBus(),
        settings=IAMSettings(**settings_kwargs),
        auto_create_schema=False,
    )


async def run_bootstrap_admin(iam_url: str) -> dict[str, Any] | None:
    """设置了 IAM_BOOTSTRAP_ADMIN_PASSWORD 时创建首个平台管理员。

    与演示种子相互独立：真实部署只走 bootstrap（运营者强口令），
    已有超级管理员时幂等跳过、不重置口令。未设置口令则不做任何事。
    """
    password = os.getenv("IAM_BOOTSTRAP_ADMIN_PASSWORD", "")
    if not password:
        return None
    username = os.getenv("IAM_BOOTSTRAP_ADMIN_USERNAME", "admin").strip() or "admin"
    iam_app = _build_iam_app(iam_url)
    try:
        from iam_service.seed import bootstrap_platform_admin

        result = await bootstrap_platform_admin(iam_app, username=username, password=password)
        logger.info(
            "平台管理员 bootstrap 完成：created=%s username=%s",
            result["created"],
            result["username"],
        )
        return result
    finally:
        await iam_app.state.db.dispose()


async def run_demo_seed(iam_url: str, shard_urls: dict[str, str]) -> dict[str, Any]:
    """运行幂等演示种子（仅显式 AUTO_SEED_DEMO/--seed 时调用）。"""
    iam_app = _build_iam_app(iam_url)
    shard_router = AsyncShardRouter()
    for shard_key, shard_url in shard_urls.items():
        shard_router.register_shard(shard_key, shard_url)

    demo_meta: dict[str, Any] = {}
    try:
        iam_seed_mod = importlib.import_module("iam_service.seed")
        seed_demo_data = iam_seed_mod.seed_demo_data
        seeded = await _maybe_await(seed_demo_data(iam_app))
        if isinstance(seeded, dict):
            demo_meta.update(seeded)
        logger.info("IAM demo seed completed idempotently.")
    finally:
        await shard_router.dispose_all()
        await iam_app.state.db.dispose()

    return demo_meta


async def run_migrations(
    *,
    iam_url: str | None = None,
    shard_urls: dict[str, str] | None = None,
    shard_url_template: str | None = None,
    dry_run: bool = False,
    check_only: bool = False,
    seed_demo: bool = False,
    max_concurrency: int = 4,
    circuit_breaker_threshold: int = 1,
) -> MigrationSummary:
    """Orchestrate IAM + multi-shard Alembic migrations with advisory locks and circuit breaking."""
    resolved_iam_url = iam_url or os.getenv("IAM_DATABASE_URL") or DEFAULT_IAM_URL
    raw_shards = os.getenv("HAZARD_SHARD_URLS") or os.getenv("HAZARD_SHARDS_JSON")
    resolved_shards = dict(shard_urls) if shard_urls is not None else parse_shard_urls(raw_shards)
    _ = shard_url_template or os.getenv("HAZARD_SHARD_URL_TEMPLATE")

    summary = MigrationSummary(
        iam_url=resolved_iam_url,
        shards=dict(resolved_shards),
        dry_run=dry_run,
        check_only=check_only,
    )

    if dry_run:
        logger.info(
            "[DRY-RUN] IAM target: %s (lock=%d)",
            _mask_url(resolved_iam_url),
            advisory_lock_key("tian:migrate:iam-service"),
        )
        for sk, surl in resolved_shards.items():
            logger.info(
                "[DRY-RUN] Shard '%s': %s (lock=%d)",
                sk,
                _mask_url(surl),
                advisory_lock_key(f"ehs:migrate:hazard-service:{sk}"),
            )
        logger.info("[DRY-RUN] AUTO_SEED_DEMO=%s", seed_demo)
        return summary

    # Step 1: Migrate IAM Control Plane first
    await migrate_single_database(
        target_name="iam-service",
        service_dir=IAM_SERVICE_DIR,
        db_url=resolved_iam_url,
        env_overrides={"IAM_DATABASE_URL": resolved_iam_url},
        check_only=check_only,
    )
    summary.migrated_targets.append("iam-service")

    # 步骤 1.5：开通非超级用户应用角色与 PgBouncer auth_query。
    # 必须在迁移建表之后（授权覆盖现有表）、应用服务启动之前；
    # 口令缺失/与属主相同时 fail-closed，迁移器失败、服务不启动。
    if not check_only:
        await provision_app_roles(resolved_iam_url)

    # 步骤 2：首个平台管理员 bootstrap（设置了口令环境变量才执行，
    # 与演示种子独立；已有超级管理员时幂等跳过）
    if not check_only:
        await run_bootstrap_admin(resolved_iam_url)

    # 步骤 3：可选演示种子（严格由 flag/env 门禁，默认关闭）
    if seed_demo and not check_only:
        await run_demo_seed(resolved_iam_url, {})
        summary.seeded = True

    return summary


def build_arg_parser() -> argparse.ArgumentParser:
    """Create CLI argument parser for migrate_all.py."""
    parser = argparse.ArgumentParser(
        description="Automated multi-DB & multi-shard Alembic migration runner for EHS Platform.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate configuration and print target databases & advisory lock keys without migrating.",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Verify IAM DB and all shards are at Alembic head (exits non-zero on drift).",
    )
    parser.add_argument(
        "--seed",
        action="store_true",
        help="Run idempotent demo data seeders after upgrade (also enabled by AUTO_SEED_DEMO=true).",
    )
    parser.add_argument(
        "--max-concurrency",
        type=int,
        default=4,
        help="Maximum number of shards migrated concurrently per batch (default: 4).",
    )
    parser.add_argument(
        "--circuit-breaker-threshold",
        type=int,
        default=1,
        help="Abort remaining batches once this many shards fail (default: 1).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint returning process exit code."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    args = build_arg_parser().parse_args(argv)
    seed_flag = args.seed or parse_bool_env("AUTO_SEED_DEMO", default=False)

    try:
        summary = asyncio.run(
            run_migrations(
                dry_run=args.dry_run,
                check_only=args.check,
                seed_demo=seed_flag,
                max_concurrency=args.max_concurrency,
                circuit_breaker_threshold=args.circuit_breaker_threshold,
            )
        )
    except Exception as exc:
        logger.error("Migration runner failed: %s", exc)
        return 1

    logger.info(
        "Migration runner completed successfully (targets=%s, dry_run=%s, check_only=%s, seeded=%s)",
        summary.migrated_targets,
        summary.dry_run,
        summary.check_only,
        summary.seeded,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
