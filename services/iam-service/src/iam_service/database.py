"""IAM 控制面数据库的异步引擎与会话管理（RLS 监听器在此统一接线）。"""

from __future__ import annotations

from collections.abc import AsyncIterator

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool
from tian_auth_sdk.pool import pool_kwargs
from tian_auth_sdk.rls import attach_pg_rls_listener, system_bypass_scope

from iam_service.models.base import IAMBase


class IAMDatabase:
    """封装 `ehs_iam_catalog_db` 的异步引擎与会话工厂。

    引擎统一挂 RLS 监听器：每个事务按已验证 ctx 写 GUC 锁定
    本集团，鉴权开启且无 ctx 时拒绝开事务（系统路径显式 bypass）。
    """

    def __init__(self, engine: AsyncEngine) -> None:
        attach_pg_rls_listener(engine)
        self.engine = engine
        self.session_factory = async_sessionmaker(
            bind=engine,
            class_=AsyncSession,
            expire_on_commit=False,
            autoflush=False,
        )

    @classmethod
    def from_url(cls, database_url: str, *, echo: bool = False) -> IAMDatabase:
        # 连接池统一口径（与 PgBouncer 每库池对齐），SQLite 返回空。
        kwargs: dict[str, object] = {"echo": echo, "future": True, **pool_kwargs(database_url)}
        if database_url.startswith("sqlite"):
            kwargs["connect_args"] = {"check_same_thread": False}
            if ":memory:" in database_url or database_url.rstrip("/") in (
                "sqlite+aiosqlite:",
                "sqlite+aiosqlite://",
            ):
                kwargs["poolclass"] = StaticPool
        engine = create_async_engine(database_url, **kwargs)
        return cls(engine)

    async def init_schema(self) -> None:
        """建全部 IAM 表（SQLite/内存测试与本地开发用，DDL 走系统 bypass）。"""
        with system_bypass_scope():
            async with self.engine.begin() as conn:
                await conn.run_sync(IAMBase.metadata.create_all)

    async def session(self) -> AsyncIterator[AsyncSession]:
        async with self.session_factory() as sess:
            yield sess

    async def dispose(self) -> None:
        await self.engine.dispose()
