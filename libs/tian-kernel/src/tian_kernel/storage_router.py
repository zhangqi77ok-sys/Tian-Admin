"""动态分库/分表路由：热加载连接池、在线双写迁移与 RLS 上下文绑定。"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from tian_auth_sdk.context import TenantContext, get_tenant_context, tenant_context_scope
from tian_auth_sdk.rls import attach_pg_rls_listener
from tian_contracts.storage import IsolationMode, MigrationState, TenantStoragePolicy


@dataclass(frozen=True)
class ResolvedStorageTarget:
    """Concrete physical execution target resolved for a tenant request."""

    policy: TenantStoragePolicy
    shard_key: str
    engine: AsyncEngine
    schema_translate_map: dict[str | None, str | None] | None
    apply_rls: bool
    dual_write_engine: AsyncEngine | None = None
    dual_write_schema_map: dict[str | None, str | None] | None = None


class DynamicEngineRegistry:
    """Hot-reloadable AsyncEngine pool registry allowing zero-restart DB shard additions."""

    def __init__(self, *, default_engine: AsyncEngine | None = None) -> None:
        self._engines: dict[str, AsyncEngine] = {}
        self._urls: dict[str, str] = {}
        if default_engine is not None:
            attach_pg_rls_listener(default_engine)
            self._engines["default"] = default_engine

    def register_engine(
        self, shard_key: str, engine: AsyncEngine, *, database_url: str | None = None
    ) -> None:
        attach_pg_rls_listener(engine)
        self._engines[shard_key] = engine
        if database_url:
            self._urls[shard_key] = database_url

    def get_or_create(self, shard_key: str, database_url: str | None = None) -> AsyncEngine:
        existing = self._engines.get(shard_key)
        if existing is not None:
            if database_url is None or self._urls.get(shard_key) == database_url:
                return existing
        if not database_url:
            if "default" in self._engines:
                return self._engines["default"]
            raise KeyError(
                f"No AsyncEngine registered for shard_key={shard_key!r} and no database_url supplied."
            )
        engine_kwargs: dict[str, Any] = {"pool_pre_ping": True}
        if not database_url.startswith("sqlite"):
            engine_kwargs.update({"pool_size": 10, "max_overflow": 20, "pool_recycle": 1800})
        engine = create_async_engine(database_url, **engine_kwargs)
        attach_pg_rls_listener(engine)
        self._engines[shard_key] = engine
        self._urls[shard_key] = database_url
        return engine

    def list_shards(self) -> list[str]:
        return sorted(self._engines.keys())

    async def remove_shard(self, shard_key: str) -> None:
        engine = self._engines.pop(shard_key, None)
        self._urls.pop(shard_key, None)
        if engine is not None:
            await engine.dispose()

    async def dispose_all(self) -> None:
        for engine in list(self._engines.values()):
            await engine.dispose()
        self._engines.clear()
        self._urls.clear()


_SAFE_IDENT_RE = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]{0,62}$")


class StorageTopologyRouter:
    """Routes tenant sessions across Shared-Table RLS, Table/Schema Shard, and Dedicated DB."""

    def __init__(self, registry: DynamicEngineRegistry) -> None:
        self._registry = registry
        self._policies: dict[str, TenantStoragePolicy] = {}

    def set_policy(self, policy: TenantStoragePolicy) -> None:
        """Hot-update a tenant's storage isolation policy without restarting the service."""
        for sname in (policy.schema_name, policy.target_schema_name):
            if sname is not None and not _SAFE_IDENT_RE.match(sname):
                raise ValueError(f"Unsafe SQL schema identifier rejected: {sname!r}")
        self._policies[policy.tenant_id] = policy
        if policy.isolation_mode == IsolationMode.DEDICATED_DB and policy.database_url:
            self._registry.get_or_create(policy.shard_key, policy.database_url)
        if (
            policy.migration_state == MigrationState.DUAL_WRITE
            and policy.target_shard_key
            and policy.target_database_url
        ):
            self._registry.get_or_create(policy.target_shard_key, policy.target_database_url)

    def get_policy(self, tenant_id: str, root_tenant_id: str | None = None) -> TenantStoragePolicy:
        if tenant_id in self._policies:
            return self._policies[tenant_id]
        if root_tenant_id and root_tenant_id in self._policies:
            return self._policies[root_tenant_id]
        return TenantStoragePolicy(
            tenant_id=tenant_id,
            root_tenant_id=root_tenant_id or tenant_id,
            isolation_mode=IsolationMode.SHARED_TABLE_RLS,
            shard_key="default",
        )

    def list_policies(self) -> list[TenantStoragePolicy]:
        return list(self._policies.values())

    def resolve(self, ctx: TenantContext) -> ResolvedStorageTarget:
        policy = self.get_policy(ctx.effective_tenant_id, ctx.root_tenant_id)
        if policy.migration_state == MigrationState.CUTOVER and policy.target_shard_key:
            primary_shard = policy.target_shard_key
            primary_url = policy.target_database_url
            primary_schema = policy.target_schema_name
        else:
            primary_shard = policy.shard_key
            primary_url = policy.database_url
            primary_schema = policy.schema_name

        engine = self._registry.get_or_create(primary_shard, primary_url)

        schema_map: dict[str | None, str | None] | None = None
        if policy.isolation_mode == IsolationMode.SHARED_DB_TABLE_SHARD and primary_schema:
            schema_map = {None: primary_schema}

        apply_rls = policy.isolation_mode == IsolationMode.SHARED_TABLE_RLS

        dual_engine: AsyncEngine | None = None
        dual_schema_map: dict[str | None, str | None] | None = None
        if policy.migration_state == MigrationState.DUAL_WRITE and policy.target_shard_key:
            dual_engine = self._registry.get_or_create(policy.target_shard_key, policy.target_database_url)
            if policy.target_schema_name:
                dual_schema_map = {None: policy.target_schema_name}

        return ResolvedStorageTarget(
            policy=policy,
            shard_key=primary_shard,
            engine=engine,
            schema_translate_map=schema_map,
            apply_rls=apply_rls,
            dual_write_engine=dual_engine,
            dual_write_schema_map=dual_schema_map,
        )

    @asynccontextmanager
    async def session(self, ctx: TenantContext) -> AsyncIterator[tuple[AsyncSession, ResolvedStorageTarget]]:
        """产出绑定租户动态库/表目标的事务级会话。

        RLS 的 GUC 由引擎监听器按 ContextVar 中的已验证 ctx 注入；
        此处只负责绑定上下文（事件回调等无中间件路径靠传入的 ctx，
        已有同集团的中间件 ctx 时保留它，不被合成 ctx 覆盖）。
        """
        target = self.resolve(ctx)
        maker = async_sessionmaker(target.engine, expire_on_commit=False)
        bound = get_tenant_context()
        effective = bound if bound is not None and bound.root_tenant_id == ctx.root_tenant_id else ctx
        with tenant_context_scope(effective):
            async with maker() as sess:
                if target.schema_translate_map:
                    conn = await sess.connection()
                    await conn.execution_options(schema_translate_map=target.schema_translate_map)
                yield sess, target

    @asynccontextmanager
    async def dual_write_session(self, target: ResolvedStorageTarget) -> AsyncIterator[AsyncSession | None]:
        """在线双写迁移的副会话（沿用主会话已绑定的 ctx），无双写目标时产出 None。"""
        if target.dual_write_engine is None:
            yield None
            return
        maker = async_sessionmaker(target.dual_write_engine, expire_on_commit=False)
        async with maker() as sess:
            if target.dual_write_schema_map:
                conn = await sess.connection()
                await conn.execution_options(schema_translate_map=target.dual_write_schema_map)
            yield sess

    def on_config_policy_change(self, raw_policy: dict[str, Any]) -> TenantStoragePolicy:
        """Hook invoked by ConfigWatcher when a tenant's storage policy is hot-reloaded."""
        policy = TenantStoragePolicy.model_validate(raw_policy)
        self.set_policy(policy)
        return policy
