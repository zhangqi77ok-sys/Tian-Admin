"""P0 回归测试（第二十三轮）：IoT 租户作用域只认已验证 ctx。

此前设备详情/调用/事件只在请求带 X-Tenant-Id 时才比对租户，
不带或伪造该头即可跨租户读设备、调用服务；设备创建/更新/
删除/遥测上报、插件实例、汇总计数与插件接入完全不绑定 ctx，
任意低权限登录账号可跨租户写删设备、往他租户设备投遥测、
读全平台计数。产品物模型与 MQTT 测试发布、在场清扫是全局
运维面，同样对任意登录账号开放。

修法：非平台/非 SYSTEM 调用方的作用域只认签名 ctx 的
effective_tenant_id，X-Tenant-Id 一律忽略；全局运维面只认
平台超管/SYSTEM；机器接入密钥可走插件接入端点（系统路径）。
显式关闭鉴权的本地开发保持兼容（存量测试口径）。
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import httpx
import iot_service.main as iot_main
import pytest
from iot_service.models import IoTBase, IoTDevice, IoTPlugin, IoTPluginInstance, IoTTelemetry
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from tian_auth_sdk.context import ActorType, TenantContext
from tian_auth_sdk.token import sign_internal_context

INTERNAL_SECRET = "test-iot-internal-secret-0123456789abcdef"
JWT_SECRET = "test-iot-jwt-secret-0123456789abcdef0123"
INGEST_KEY = "test-iot-ingest-key-0123456789abcdef"


def _signed(tenant_id: str = "t_a", *, platform: bool = False) -> dict[str, str]:
    ctx = TenantContext(
        user_id="u_platform" if platform else "u_a",
        actor_tenant_id="platform" if platform else tenant_id,
        effective_tenant_id="platform" if platform else tenant_id,
        root_tenant_id="platform" if platform else "root_a",
        effective_tenant_path="/platform/" if platform else f"/root_a/{tenant_id}/",
        db_shard_key="shard_01",
        perm_version=1,
        trace_id="trace-iot-ctx",
        actor_type=ActorType.HUMAN,
    )
    return {"X-Internal-Context": sign_internal_context(ctx, INTERNAL_SECRET)}


@pytest.fixture
async def iot_env(monkeypatch) -> AsyncIterator[httpx.AsyncClient]:
    monkeypatch.setenv("SERVICE_AUTH_REQUIRED", "true")
    monkeypatch.setenv("JWT_SECRET", JWT_SECRET)
    monkeypatch.setenv("INTERNAL_AUTH_SECRET", INTERNAL_SECRET)
    monkeypatch.setenv("IOT_INGEST_API_KEY", INGEST_KEY)
    monkeypatch.setenv("MQTT_ENABLED", "false")
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(IoTBase.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        dev_a = IoTDevice(id="dev-a", tenant_id="t_a", device_code="DEV-A", name="甲设备")
        dev_b = IoTDevice(id="dev-b", tenant_id="t_b", device_code="DEV-B", name="乙设备")
        plugin = IoTPlugin(
            id="plug-1",
            plugin_code="mqtt-json",
            name="MQTT JSON",
            entry_point="driver:MqttJsonDriver",
            status="ENABLED",
        )
        session.add_all(
            [
                dev_a,
                dev_b,
                plugin,
                IoTPluginInstance(
                    id="inst-a", plugin_id="plug-1", tenant_id="t_a", name="甲实例"
                ),
                IoTPluginInstance(
                    id="inst-b", plugin_id="plug-1", tenant_id="t_b", name="乙实例",
                    config_json={"endpoint": "secret-b"},
                ),
                IoTTelemetry(
                    device_id="dev-b", metric_key="temperature",
                    metric_value="99", is_alarm=True,
                ),
            ]
        )
        await session.commit()
    monkeypatch.setattr(iot_main, "SessionLocal", factory)
    iot_main._meta_cache.invalidate()
    iot_main._invalidate_iot_count_caches()

    async def _override() -> AsyncIterator[AsyncSession]:
        async with factory() as session:
            yield session

    iot_main.app.dependency_overrides[iot_main.get_session] = _override
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=iot_main.app), base_url="http://iot"
    ) as client:
        yield client
    iot_main.app.dependency_overrides.clear()
    iot_main._meta_cache.invalidate()
    iot_main._invalidate_iot_count_caches()
    await engine.dispose()


async def test_iot_device_scope_only_from_ctx(iot_env: httpx.AsyncClient) -> None:
    hdr = _signed()
    # 不带 X-Tenant-Id、伪造 X-Tenant-Id 都不能读他租户设备
    for extra in ({}, {"X-Tenant-Id": "t_b"}):
        r = await iot_env.get("/api/v1/iot/devices/dev-b", headers={**hdr, **extra})
        assert r.status_code == 404, r.text
    r = await iot_env.get("/api/v1/iot/devices/dev-a", headers=hdr)
    assert r.status_code == 200, r.text
    # 平台超管仍可跨租户读
    r = await iot_env.get("/api/v1/iot/devices/dev-b", headers=_signed(platform=True))
    assert r.status_code == 200, r.text

    # 跨租户创建/更新/删除/上报一律拒绝，本租户创建时租户以 ctx 为准
    r = await iot_env.post(
        "/api/v1/iot/devices", headers=hdr,
        json={"tenant_id": "t_b", "device_code": "DEV-X", "name": "越权设备"},
    )
    assert r.status_code == 403, r.text
    r = await iot_env.post(
        "/api/v1/iot/devices", headers=hdr,
        json={"device_code": "DEV-A2", "name": "甲新设备"},
    )
    assert r.status_code == 201, r.text
    assert r.json()["tenant_id"] == "t_a"
    r = await iot_env.put(
        "/api/v1/iot/devices/dev-b", headers=hdr, json={"name": "篡改"}
    )
    assert r.status_code == 404, r.text
    r = await iot_env.delete("/api/v1/iot/devices/dev-b", headers=hdr)
    assert r.status_code == 404, r.text
    r = await iot_env.post(
        "/api/v1/iot/devices/dev-b/telemetry", headers=hdr,
        json={"metric_key": "temperature", "metric_value": "1"},
    )
    assert r.status_code == 404, r.text


async def test_iot_summary_instances_and_global_ops_scope(iot_env: httpx.AsyncClient) -> None:
    hdr = _signed()
    r = await iot_env.get("/api/v1/iot/summary", headers=hdr)
    assert r.status_code == 200, r.text
    assert r.json()["total_devices"] == 1
    assert r.json()["alarm_count"] == 0
    assert r.json()["telemetry_count"] == 0

    r = await iot_env.get("/api/v1/iot/plugin-instances", headers=hdr)
    assert r.status_code == 200, r.text
    assert [i["id"] for i in r.json()["items"]] == ["inst-a"]
    r = await iot_env.post(
        "/api/v1/iot/plugin-instances", headers=hdr,
        json={"plugin_id": "plug-1", "tenant_id": "t_b", "name": "越权实例"},
    )
    assert r.status_code == 403, r.text

    # 全局运维面：产品物模型写、MQTT 测试发布、在场清扫仅平台超管
    r = await iot_env.post(
        "/api/v1/iot/products", headers=hdr,
        json={"product_code": "P-X", "name": "越权产品"},
    )
    assert r.status_code == 403, r.text
    r = await iot_env.post(
        "/api/v1/iot/mqtt/test-publish", headers=hdr,
        json={"device_code": "DEV-B", "payload": {"temperature": 1}},
    )
    assert r.status_code == 403, r.text
    r = await iot_env.post("/api/v1/iot/presence/sweep", headers=hdr)
    assert r.status_code == 403, r.text


async def test_iot_plugin_ingest_scope_and_machine_key(iot_env: httpx.AsyncClient) -> None:
    hdr = _signed()
    # 登录用户伪造 X-Tenant-Id 也写不进他租户设备
    r = await iot_env.post(
        "/api/v1/iot/plugins/mqtt-json/ingest",
        headers={**hdr, "X-Tenant-Id": "t_b"},
        json={"device_code": "DEV-B", "properties": {"temperature": 1}},
    )
    assert r.status_code == 200, r.text
    assert r.json()["devices_processed"] == 0
    assert r.json()["rejected_cross_tenant"] == 1
    # 本租户设备正常接入
    r = await iot_env.post(
        "/api/v1/iot/plugins/mqtt-json/ingest", headers=hdr,
        json={"device_code": "DEV-A", "properties": {"temperature": 20}},
    )
    assert r.status_code == 200, r.text
    assert r.json()["devices_processed"] == 1
    # 机器接入密钥（无用户 ctx）是系统路径，可代任意租户接入
    r = await iot_env.post(
        "/api/v1/iot/plugins/mqtt-json/ingest",
        headers={"X-IoT-Ingest-Key": INGEST_KEY},
        json={"device_code": "DEV-B", "properties": {"temperature": 30}},
    )
    assert r.status_code == 200, r.text
    assert r.json()["devices_processed"] == 1
    # 错误密钥且无登录态：401
    r = await iot_env.post(
        "/api/v1/iot/plugins/mqtt-json/ingest",
        headers={"X-IoT-Ingest-Key": "wrong"},
        json={"device_code": "DEV-B", "properties": {"temperature": 30}},
    )
    assert r.status_code == 401, r.text
