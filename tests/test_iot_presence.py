"""Protocol-aware device presence: policy, timeout sweep, alarm split, gateway children."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from iot_service.main import app, get_session
from iot_service.models import IoTBase, IoTDevice, IoTPlugin, IoTProduct
from iot_service.presence import default_presence_policy, resolve_presence_policy
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine


def test_protocol_plugins_have_different_presence_policies() -> None:
    mqtt = default_presence_policy("MQTT")
    http = default_presence_policy("HTTP")
    modbus = default_presence_policy("MODBUS_TCP")
    assert mqtt["mode"] == "SESSION"
    assert mqtt["supports_lwt"] is True
    assert http["mode"] == "HEARTBEAT"
    assert http["timeout_sec"] > mqtt["timeout_sec"]
    assert modbus["mode"] == "POLL"
    assert modbus["miss_threshold"] >= 3


def test_product_override_beats_protocol_default() -> None:
    policy = resolve_presence_policy(
        protocol="HTTP",
        plugin_policy=None,
        product_timeout_sec=900,
        product_interval_sec=300,
    )
    assert policy["timeout_sec"] == 900
    assert policy["mode"] == "HEARTBEAT"


@pytest.fixture
async def presence_client() -> AsyncIterator[httpx.AsyncClient]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(IoTBase.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    now = datetime.now(UTC)

    async with session_factory() as session:
        mqtt_plugin = IoTPlugin(
            plugin_code="builtin-mqtt-json",
            name="MQTT",
            protocol="MQTT",
            entry_point="driver:MqttJsonDriver",
            status="ENABLED",
        )
        http_plugin = IoTPlugin(
            plugin_code="http-json",
            name="HTTP",
            protocol="HTTP",
            entry_point="driver:MqttJsonDriver",
            status="ENABLED",
        )
        session.add_all([mqtt_plugin, http_plugin])
        await session.flush()
        mqtt_prod = IoTProduct(
            product_code="mqtt-sensor",
            name="MQTT 传感器",
            plugin_id=mqtt_plugin.id,
            presence_timeout_sec=60,
        )
        http_prod = IoTProduct(
            product_code="http-meter",
            name="HTTP 电表",
            plugin_id=http_plugin.id,
            report_interval_sec=300,
        )
        gw_prod = IoTProduct(
            product_code="gw-1",
            name="工业网关",
            plugin_id=mqtt_plugin.id,
            category="GATEWAY",
            presence_timeout_sec=60,
        )
        session.add_all([mqtt_prod, http_prod, gw_prod])
        await session.flush()
        session.add_all(
            [
                IoTDevice(
                    product_id=mqtt_prod.id,
                    device_code="MQTT-FRESH",
                    name="刚上报的 MQTT 设备",
                    protocol="MQTT",
                    online_status="ONLINE",
                    alarm_active=True,
                    status="ONLINE",
                    last_seen_at=now,
                ),
                IoTDevice(
                    product_id=mqtt_prod.id,
                    device_code="MQTT-STALE",
                    name="超时的 MQTT 设备",
                    protocol="MQTT",
                    online_status="ONLINE",
                    status="ONLINE",
                    last_seen_at=now - timedelta(seconds=180),
                ),
                IoTDevice(
                    product_id=http_prod.id,
                    device_code="HTTP-SLEEP",
                    name="休眠 HTTP 电表",
                    protocol="HTTP",
                    online_status="ONLINE",
                    status="ONLINE",
                    last_seen_at=now - timedelta(seconds=180),
                ),
                IoTDevice(
                    product_id=gw_prod.id,
                    device_code="GW-OFF",
                    name="离线网关",
                    category="GATEWAY",
                    protocol="MQTT",
                    online_status="OFFLINE",
                    status="OFFLINE",
                    last_seen_at=now - timedelta(seconds=180),
                ),
                IoTDevice(
                    product_id=mqtt_prod.id,
                    device_code="CHILD-1",
                    name="网关子设备",
                    protocol="MQTT",
                    gateway_code="GW-OFF",
                    online_status="ONLINE",
                    status="ONLINE",
                    last_seen_at=now,
                ),
            ]
        )
        await session.commit()

    async def _override_session() -> AsyncIterator[AsyncSession]:
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_session] = _override_session
    transport = httpx.ASGITransport(app=app)
    try:
        async with httpx.AsyncClient(transport=transport, base_url="http://iot") as client:
            yield client
    finally:
        app.dependency_overrides.clear()
        await engine.dispose()


async def test_sweep_uses_protocol_timeouts_and_keeps_alarm_independent(
    presence_client: httpx.AsyncClient,
) -> None:
    swept = await presence_client.post("/api/v1/iot/presence/sweep")
    assert swept.status_code == 200, swept.text

    listed = await presence_client.get("/api/v1/iot/devices", params={"page": 1, "page_size": 20})
    assert listed.status_code == 200, listed.text
    rows = {item["device_code"]: item for item in listed.json()["items"]}

    assert rows["MQTT-FRESH"]["online_status"] == "ONLINE"
    assert rows["MQTT-FRESH"]["alarm_active"] is True
    assert rows["MQTT-STALE"]["online_status"] == "OFFLINE"
    assert rows["HTTP-SLEEP"]["online_status"] == "ONLINE"
    assert rows["CHILD-1"]["online_status"] == "GATEWAY_OFFLINE"

    online = await presence_client.get(
        "/api/v1/iot/devices", params={"page": 1, "page_size": 20, "status": "ONLINE"}
    )
    online_codes = {item["device_code"] for item in online.json()["items"]}
    assert "MQTT-FRESH" in online_codes
    assert "MQTT-STALE" not in online_codes

    summary = await presence_client.get("/api/v1/iot/summary")
    body = summary.json()
    assert body["online_devices"] >= 2
    assert body["offline_devices"] >= 2
    assert body["alarm_devices"] >= 1
