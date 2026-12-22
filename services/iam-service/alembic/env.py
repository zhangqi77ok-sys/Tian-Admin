"""Async/Sync Alembic environment targeting ehs_iam_catalog_db (PostgreSQL 16 & SQLite)."""

from __future__ import annotations

import asyncio
import os
from concurrent.futures import ThreadPoolExecutor
from logging.config import fileConfig

from alembic import context
from iam_service.config import IAMSettings
from iam_service.models import IAMBase
from sqlalchemy import engine_from_config, pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config

config = context.config
if config.config_file_name is not None and not config.attributes.get("skip_logging_config"):
    fileConfig(config.config_file_name)

target_metadata = IAMBase.metadata


def get_url() -> str:
    """Resolve target database URL from attributes -> IAM_DATABASE_URL -> alembic.ini -> settings."""
    attr_url = config.attributes.get("database_url")
    if attr_url:
        return str(attr_url)
    env_url = os.getenv("IAM_DATABASE_URL", "").strip()
    if env_url:
        return env_url
    ini_url = config.get_main_option("sqlalchemy.url")
    if ini_url:
        return ini_url
    return IAMSettings().database_url


def _is_async_url(url: str) -> bool:
    return "+asyncpg" in url or "+aiosqlite" in url or "+psycopg_async" in url


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode (emits PostgreSQL 16 SQL script)."""
    context.configure(
        url=get_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations(url: str) -> None:
    configuration = config.get_section(config.config_ini_section, {})
    configuration["sqlalchemy.url"] = url
    connectable = async_engine_from_config(
        configuration,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    try:
        async with connectable.connect() as connection:
            await connection.run_sync(do_run_migrations)
    finally:
        await connectable.dispose()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode (supports asyncpg, aiosqlite, and sync drivers)."""
    provided_connection = config.attributes.get("connection")
    if provided_connection is not None:
        do_run_migrations(provided_connection)
        return

    url = get_url()
    if not _is_async_url(url):
        configuration = config.get_section(config.config_ini_section, {})
        configuration["sqlalchemy.url"] = url
        connectable = engine_from_config(
            configuration,
            prefix="sqlalchemy.",
            poolclass=pool.NullPool,
        )
        try:
            with connectable.connect() as connection:
                do_run_migrations(connection)
        finally:
            connectable.dispose()
        return

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        asyncio.run(run_async_migrations(url))
    else:
        with ThreadPoolExecutor(max_workers=1) as pool_exec:
            pool_exec.submit(asyncio.run, run_async_migrations(url)).result()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
