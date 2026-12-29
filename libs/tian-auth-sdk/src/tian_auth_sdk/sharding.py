"""Co-located multi-shard async router, sticky read tracking, and UUIDv7 shard-gene helpers."""

from __future__ import annotations

import hashlib
import os
import time
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass

from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine
from sqlalchemy.pool import StaticPool

from tian_auth_sdk.context import get_tenant_context
from tian_auth_sdk.pool import pool_kwargs
from tian_auth_sdk.rls import attach_pg_rls_listener


class MissingShardKeyError(RuntimeError):
    """Raised when a sharded database session is requested without a shard_key or active TenantContext."""


class UnknownShardError(KeyError):
    """Raised when a requested db_shard_key has not been registered with AsyncShardRouter."""


class ShardConfig(BaseModel):
    """Connection configuration for a single logical database shard."""

    shard_key: str
    primary_url: str
    replica_url: str | None = None
    pool_size: int = 10
    max_overflow: int = 10
    echo: bool = False
    enable_rls: bool = True


def shard_gene_from_key(shard_key: str) -> int:
    """Deterministically map a shard key string to a 12-bit integer shard gene (0..4095)."""
    digest = hashlib.sha256(shard_key.encode("utf-8")).digest()
    return int.from_bytes(digest[:2], "big") & 0x0FFF


def generate_uuid7(shard_gene: int | None = None) -> str:
    """Generate an RFC 9562 time-ordered UUIDv7 string, optionally embedding a 12-bit shard gene.

    Layout (128 bits):
    - bits 127..80 (48 bits): Unix epoch timestamp in milliseconds
    - bits  79..76 ( 4 bits): version = 0b0111 (7)
    - bits  75..64 (12 bits): rand_a (stores `shard_gene & 0x0FFF` when provided, else random)
    - bits  63..62 ( 2 bits): variant = 0b10
    - bits  61..0  (62 bits): rand_b (cryptographically random)
    """
    if shard_gene is not None and not (0 <= shard_gene <= 0x0FFF):
        raise ValueError("shard_gene must be an integer between 0 and 4095 (12-bit).")

    unix_ms = time.time_ns() // 1_000_000
    rand_bytes = os.urandom(10)

    if shard_gene is not None:
        rand_a = shard_gene & 0x0FFF
    else:
        rand_a = int.from_bytes(rand_bytes[:2], "big") & 0x0FFF

    rand_b = int.from_bytes(rand_bytes[2:10], "big") & ((1 << 62) - 1)

    value = (
        ((unix_ms & ((1 << 48) - 1)) << 80)
        | (0x7 << 76)
        | (rand_a << 64)
        | (0b10 << 62)
        | rand_b
    )
    return str(uuid.UUID(int=value))


def extract_shard_gene(record_id: str | uuid.UUID) -> int:
    """Extract the 12-bit shard gene (`rand_a`) embedded in a UUIDv7 identifier."""
    parsed = record_id if isinstance(record_id, uuid.UUID) else uuid.UUID(str(record_id))
    return (parsed.int >> 64) & 0x0FFF


@dataclass
class _ShardEntry:
    config: ShardConfig
    primary: AsyncEngine
    replica: AsyncEngine | None


def _create_engine_for_url(
    url: str,
    *,
    pool_size: int,
    max_overflow: int,
    echo: bool,
    enable_rls: bool,
) -> AsyncEngine:
    is_sqlite = url.startswith("sqlite")
    kwargs: dict[str, object] = {"echo": echo}

    if is_sqlite:
        kwargs["connect_args"] = {"check_same_thread": False}
        if ":memory:" in url or url.rstrip("/") in ("sqlite+aiosqlite:", "sqlite+aiosqlite://"):
            kwargs["poolclass"] = StaticPool
    else:
        # 超时/回收/pre_ping 走统一口径，池大小可由分片配置覆盖。
        kwargs.update(pool_kwargs(url))
        kwargs["pool_size"] = pool_size
        kwargs["max_overflow"] = max_overflow

    engine = create_async_engine(url, **kwargs)
    if enable_rls:
        attach_pg_rls_listener(engine.sync_engine)
    return engine


class AsyncShardRouter:
    """Routes AsyncSession requests to co-located shard DBs with sticky read-your-own-writes."""

    def __init__(
        self,
        *,
        sticky_ttl_seconds: float = 5.0,
        attach_rls: bool = True,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._sticky_ttl_seconds = sticky_ttl_seconds
        self._attach_rls = attach_rls
        self._clock = clock or time.monotonic
        self._shards: dict[str, _ShardEntry] = {}
        self._sticky_writes: dict[str, float] = {}

    @property
    def registered_shards(self) -> list[str]:
        """Return list of registered shard keys."""
        return list(self._shards.keys())

    def register_shard(
        self,
        shard_key: str,
        primary_url: str,
        replica_url: str | None = None,
        *,
        pool_size: int = 10,
        max_overflow: int = 10,
        echo: bool = False,
        enable_rls: bool | None = None,
    ) -> ShardConfig:
        """Register a logical shard's primary (and optional read replica) async database engine."""
        if not shard_key:
            raise ValueError("shard_key must not be empty.")

        rls_flag = self._attach_rls if enable_rls is None else enable_rls
        cfg = ShardConfig(
            shard_key=shard_key,
            primary_url=primary_url,
            replica_url=replica_url,
            pool_size=pool_size,
            max_overflow=max_overflow,
            echo=echo,
            enable_rls=rls_flag,
        )
        primary = _create_engine_for_url(
            primary_url,
            pool_size=pool_size,
            max_overflow=max_overflow,
            echo=echo,
            enable_rls=rls_flag,
        )
        replica = (
            _create_engine_for_url(
                replica_url,
                pool_size=pool_size,
                max_overflow=max_overflow,
                echo=echo,
                enable_rls=rls_flag,
            )
            if replica_url
            else None
        )
        self._shards[shard_key] = _ShardEntry(config=cfg, primary=primary, replica=replica)
        return cfg

    def get_shard_config(self, shard_key: str) -> ShardConfig:
        """Return the ShardConfig for a registered shard."""
        entry = self._shards.get(shard_key)
        if entry is None:
            raise UnknownShardError(f"Shard '{shard_key}' is not registered.")
        return entry.config

    def get_all_primary_engines(self) -> dict[str, AsyncEngine]:
        """Return a mapping of shard_key -> primary AsyncEngine (useful for DDL/migrations)."""
        return {key: entry.primary for key, entry in self._shards.items()}

    def mark_write_sticky(self, tenant_id: str, user_id: str) -> None:
        """Record a recent write so subsequent reads for (tenant_id, user_id) route to primary."""
        expires_at = self._clock() + self._sticky_ttl_seconds
        self._sticky_writes[f"{tenant_id}:{user_id}"] = expires_at

    def _prune_and_check_sticky(self, key: str) -> bool:
        expires_at = self._sticky_writes.get(key)
        if expires_at is None:
            return False
        if self._clock() > expires_at:
            self._sticky_writes.pop(key, None)
            return False
        return True

    def is_write_sticky(self, key_or_tenant: str, user_id: str | None = None) -> bool:
        """Check whether a sticky write window is active for the key or (tenant_id, user_id)."""
        if user_id is not None:
            return self._prune_and_check_sticky(f"{key_or_tenant}:{user_id}")
        return self._prune_and_check_sticky(key_or_tenant)

    def resolve_engine(
        self,
        shard_key: str | None = None,
        *,
        read_only: bool = False,
        sticky_user_key: str | None = None,
    ) -> tuple[AsyncEngine, bool]:
        """Resolve the target AsyncEngine and return `(engine, routed_to_primary)`.

        Raises `MissingShardKeyError` if `shard_key` is omitted and no `TenantContext` is active.
        """
        ctx = get_tenant_context()
        resolved_key = shard_key
        if not resolved_key:
            if ctx is None or not ctx.db_shard_key:
                raise MissingShardKeyError(
                    "Cannot route database session: no shard_key provided and no active TenantContext."
                )
            resolved_key = ctx.db_shard_key

        entry = self._shards.get(resolved_key)
        if entry is None:
            raise UnknownShardError(f"Shard '{resolved_key}' is not registered.")

        if not read_only or entry.replica is None:
            return entry.primary, True

        # Check sticky read-your-own-writes override
        candidate_keys: list[str] = []
        if sticky_user_key:
            candidate_keys.append(sticky_user_key)
            if ctx is not None and ":" not in sticky_user_key:
                candidate_keys.append(f"{ctx.effective_tenant_id}:{sticky_user_key}")
                candidate_keys.append(f"{ctx.actor_tenant_id}:{sticky_user_key}")
        if ctx is not None:
            candidate_keys.append(f"{ctx.effective_tenant_id}:{ctx.user_id}")
            candidate_keys.append(f"{ctx.actor_tenant_id}:{ctx.user_id}")
            candidate_keys.append(f"{ctx.root_tenant_id}:{ctx.user_id}")

        for key in candidate_keys:
            if self._prune_and_check_sticky(key):
                return entry.primary, True

        return entry.replica, False

    def get_engine(
        self,
        shard_key: str | None = None,
        *,
        read_only: bool = False,
        sticky_user_key: str | None = None,
    ) -> AsyncEngine:
        """Resolve and return the target AsyncEngine for the request."""
        engine, _ = self.resolve_engine(
            shard_key,
            read_only=read_only,
            sticky_user_key=sticky_user_key,
        )
        return engine

    @asynccontextmanager
    async def get_session(
        self,
        shard_key: str | None = None,
        *,
        read_only: bool = False,
        sticky_user_key: str | None = None,
    ) -> AsyncIterator[AsyncSession]:
        """Yield an AsyncSession bound to the resolved shard primary or read replica."""
        engine = self.get_engine(
            shard_key,
            read_only=read_only,
            sticky_user_key=sticky_user_key,
        )
        async with AsyncSession(engine, expire_on_commit=False) as session:
            yield session

    async def dispose_all(self) -> None:
        """Dispose all registered primary and replica database engines."""
        for entry in self._shards.values():
            await entry.primary.dispose()
            if entry.replica is not None:
                await entry.replica.dispose()
        self._shards.clear()
        self._sticky_writes.clear()
