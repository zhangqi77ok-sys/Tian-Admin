"""Async SQLAlchemy engine and session management for IAM control-plane DB."""

from __future__ import annotations

from collections.abc import AsyncIterator

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool

from iam_service.models.base import IAMBase


class IAMDatabase:
    """Encapsulates async engine and session factory for `ehs_iam_catalog_db`."""

    def __init__(self, engine: AsyncEngine) -> None:
        self.engine = engine
        self.session_factory = async_sessionmaker(
            bind=engine,
            class_=AsyncSession,
            expire_on_commit=False,
            autoflush=False,
        )

    @classmethod
    def from_url(cls, database_url: str, *, echo: bool = False) -> IAMDatabase:
        kwargs: dict[str, object] = {"echo": echo, "future": True}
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
        """Create all IAM tables (useful for SQLite/in-memory tests and local dev)."""
        async with self.engine.begin() as conn:
            await conn.run_sync(IAMBase.metadata.create_all)

    async def session(self) -> AsyncIterator[AsyncSession]:
        async with self.session_factory() as sess:
            yield sess

    async def dispose(self) -> None:
        await self.engine.dispose()
