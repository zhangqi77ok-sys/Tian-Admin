"""Tests for v2 microkernel: hot-reload config center & dynamic DB/table sharding router."""

from __future__ import annotations

import logging
import uuid

import pytest
from pydantic import BaseModel, Field
from sqlalchemy import Column, Integer, String, select
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.orm import DeclarativeBase
from tian_auth_sdk.context import TenantContext
from tian_contracts.config import ConfigScope
from tian_contracts.storage import IsolationMode, MigrationState, TenantStoragePolicy
from tian_kernel.config_center import ConfigValidationError, ConfigWatcher, DistributedConfigCenter
from tian_kernel.messaging import InMemoryEventBroker, NatsJetStreamBroker, build_event_broker
from tian_kernel.observability import set_runtime_log_level
from tian_kernel.storage_router import DynamicEngineRegistry, StorageTopologyRouter


class RateLimitConfig(BaseModel):
    max_rpm: int = Field(ge=10, le=100_000)
    burst: int = Field(ge=1, le=10_000)


class DemoBase(DeclarativeBase):
    pass


class DemoItem(DemoBase):
    __tablename__ = "demo_items"
    id = Column(Integer, primary_key=True, autoincrement=True)
    tenant_id = Column(String(36), nullable=False)
    name = Column(String(100), nullable=False)


def _ctx(tenant_id: str, root_tenant_id: str | None = None) -> TenantContext:
    rtid = root_tenant_id or tenant_id
    return TenantContext(
        user_id="u_1",
        actor_tenant_id=tenant_id,
        effective_tenant_id=tenant_id,
        root_tenant_id=rtid,
        effective_tenant_path=f"/{rtid}/",
        db_shard_key="default",
        perm_version=1,
        trace_id=uuid.uuid4().hex,
    )


async def test_distributed_config_3tier_inheritance_validation_rollback_and_hot_reload() -> None:
    broker = InMemoryEventBroker()
    center = DistributedConfigCenter(broker=broker)
    center.register_schema("gateway", "rate_limit", RateLimitConfig)

    watcher = ConfigWatcher(center, service_name="form-service", broker=broker)
    observed_versions: list[int] = []
    watcher.watch(
        "gateway",
        "rate_limit",
        lambda entry: observed_versions.append(entry.version),
        schema=RateLimitConfig,
    )

    # 1. Global -> Service -> Tenant 3-tier precedence
    await center.put("gateway", "rate_limit", {"max_rpm": 600, "burst": 60}, scope=ConfigScope.GLOBAL)
    await center.put(
        "gateway",
        "rate_limit",
        {"max_rpm": 1200, "burst": 120},
        scope=ConfigScope.SERVICE,
        scope_id="form-service",
    )
    await center.put(
        "gateway",
        "rate_limit",
        {"max_rpm": 5000, "burst": 500},
        scope=ConfigScope.TENANT,
        scope_id="t_vip",
    )

    assert center.get_effective("gateway", "rate_limit")["max_rpm"] == 600
    assert center.get_effective("gateway", "rate_limit", service_name="form-service")["max_rpm"] == 1200
    assert (
        center.get_effective("gateway", "rate_limit", service_name="form-service", tenant_id="t_vip")[
            "max_rpm"
        ]
        == 5000
    )
    assert len(observed_versions) >= 2

    # 2. Invalid config is rejected by Pydantic schema without corrupting live snapshot
    with pytest.raises(ConfigValidationError):
        await center.put("gateway", "rate_limit", {"max_rpm": -5, "burst": 0}, scope=ConfigScope.GLOBAL)
    assert center.get_effective("gateway", "rate_limit")["max_rpm"] == 600

    # 3. Version update & rollback
    v2 = await center.put("gateway", "rate_limit", {"max_rpm": 900, "burst": 90}, scope=ConfigScope.GLOBAL)
    assert v2.version == 2
    v3 = await center.rollback("gateway", "rate_limit", target_version=1, scope=ConfigScope.GLOBAL)
    assert v3.version == 3
    assert v3.value["max_rpm"] == 600

    # 4. Hot-reload runtime log level callback
    watcher.watch("runtime", "log_level", lambda entry: set_runtime_log_level(str(entry.value)))
    await center.put("runtime", "log_level", "DEBUG", scope=ConfigScope.SERVICE, scope_id="form-service")
    assert logging.getLogger().level == logging.DEBUG
    set_runtime_log_level("INFO")


async def test_dynamic_storage_router_db_vs_table_and_dual_write_cutover() -> None:
    shared_engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    dedicated_engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with shared_engine.begin() as conn:
        await conn.run_sync(DemoBase.metadata.create_all)
    async with dedicated_engine.begin() as conn:
        await conn.run_sync(DemoBase.metadata.create_all)

    registry = DynamicEngineRegistry(default_engine=shared_engine)
    registry.register_engine("dedicated_vip", dedicated_engine)
    router = StorageTopologyRouter(registry)

    # 1. Default SMB tenant -> SHARED_TABLE_RLS on shared_engine
    smb_ctx = _ctx("t_smb")
    target_smb = router.resolve(smb_ctx)
    assert target_smb.policy.isolation_mode == IsolationMode.SHARED_TABLE_RLS
    assert target_smb.apply_rls is True
    assert target_smb.engine is shared_engine

    # 2. Mid-size tenant switched dynamically to SHARED_DB_TABLE_SHARD (schema_translate_map)
    router.set_policy(
        TenantStoragePolicy(
            tenant_id="t_mid",
            root_tenant_id="t_mid",
            isolation_mode=IsolationMode.SHARED_DB_TABLE_SHARD,
            shard_key="default",
            schema_name="tenant_mid_schema",
        )
    )
    target_mid = router.resolve(_ctx("t_mid"))
    assert target_mid.apply_rls is False
    assert target_mid.schema_translate_map == {None: "tenant_mid_schema"}

    # 3. VIP tenant starts online DUAL_WRITE migration from shared -> dedicated_vip
    vip_ctx = _ctx("t_vip")
    router.set_policy(
        TenantStoragePolicy(
            tenant_id="t_vip",
            root_tenant_id="t_vip",
            isolation_mode=IsolationMode.SHARED_TABLE_RLS,
            shard_key="default",
            migration_state=MigrationState.DUAL_WRITE,
            target_shard_key="dedicated_vip",
        )
    )
    async with router.session(vip_ctx) as (primary_sess, target):
        assert target.dual_write_engine is dedicated_engine
        primary_sess.add(DemoItem(tenant_id="t_vip", name="dual-written-row"))
        await primary_sess.commit()
        async with router.dual_write_session(target) as sec_sess:
            assert sec_sess is not None
            sec_sess.add(DemoItem(tenant_id="t_vip", name="dual-written-row"))
            await sec_sess.commit()

    # 4. Hot CUTOVER to dedicated_vip without restart
    router.set_policy(
        TenantStoragePolicy(
            tenant_id="t_vip",
            root_tenant_id="t_vip",
            isolation_mode=IsolationMode.DEDICATED_DB,
            shard_key="default",
            migration_state=MigrationState.CUTOVER,
            target_shard_key="dedicated_vip",
        )
    )
    async with router.session(vip_ctx) as (sess, target_after):
        assert target_after.engine is dedicated_engine
        assert target_after.shard_key == "dedicated_vip"
        rows = (await sess.execute(select(DemoItem).where(DemoItem.tenant_id == "t_vip"))).scalars().all()
        assert len(rows) == 1
        assert rows[0].name == "dual-written-row"

    await registry.dispose_all()


def test_build_event_broker_selects_nats_when_url_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("NATS_URL", raising=False)
    assert isinstance(build_event_broker(), InMemoryEventBroker)

    monkeypatch.setenv("NATS_URL", "nats://nats:4222")
    broker = build_event_broker()
    assert isinstance(broker, NatsJetStreamBroker)
