"""Comprehensive tests for IoT protocols, TSL (properties/events/services), and state transitions."""

from __future__ import annotations

import io
import json
import zipfile
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import iot_service.main as iot_main
import pytest
from iot_service.models import IoTBase, IoTDevice
from iot_service.presence import default_presence_policy, resolve_presence_policy
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine


def _build_plugin_zip(
    *,
    plugin_code: str,
    protocol: str,
    name: str,
    include_decode: bool = True,
) -> bytes:
    manifest = {
        "plugin_code": plugin_code,
        "name": name,
        "version": "1.0.0",
        "protocol": protocol,
        "entry_point": "driver:CustomDriver",
        "config_schema": {
            "type": "object",
            "properties": {
                "endpoint": {"type": "string", "title": "接入地址"},
            },
        },
    }
    decode_method = (
        """
    def decode(self, raw_payload: dict[str, Any]) -> list[dict[str, Any]] | dict[str, Any]:
        if "batch" in raw_payload:
            return raw_payload["batch"]
        return {
            "device_code": str(raw_payload.get("sn", "")),
            "properties": raw_payload.get("data", {}),
            "events": raw_payload.get("events", []),
        }
"""
        if include_decode
        else ""
    )
    driver_code = f'''"""Generated test protocol driver."""
from __future__ import annotations
from typing import Any


class CustomDriver:
    def start(self, config: dict[str, Any]) -> None:
        self.config = config
{decode_method}
    def encode_command(self, service_code: str, params: dict[str, Any]) -> dict[str, Any]:
        return {{"protocol": "{protocol}", "service": service_code, "params": params}}

    def stop(self) -> None:
        pass
'''
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False))
        zf.writestr("driver.py", driver_code)
    return buf.getvalue()


@pytest.fixture
async def iot_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[tuple[httpx.AsyncClient, async_sessionmaker[AsyncSession]]]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(IoTBase.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    monkeypatch.setenv("MQTT_ENABLED", "false")
    monkeypatch.setenv("IOT_PLUGIN_DIR", str(tmp_path / "plugins"))
    monkeypatch.setattr(iot_main, "SessionLocal", session_factory)

    import iot_service.plugin_runtime as pr

    monkeypatch.setattr(pr, "PLUGIN_DIR", tmp_path / "plugins")

    iot_main._meta_cache.invalidate()

    async def _override_get_session() -> AsyncIterator[AsyncSession]:
        async with session_factory() as session:
            yield session

    iot_main.app.dependency_overrides[iot_main.get_session] = _override_get_session
    transport = httpx.ASGITransport(app=iot_main.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client, session_factory
    iot_main.app.dependency_overrides.clear()
    iot_main._meta_cache.invalidate()
    await engine.dispose()


def test_presence_policies_cover_all_protocol_types() -> None:
    assert default_presence_policy("MQTT")["mode"] == "SESSION"
    assert default_presence_policy("MQTT")["supports_lwt"] is True
    assert default_presence_policy("HTTP")["mode"] == "HEARTBEAT"
    assert default_presence_policy("MODBUS_TCP")["mode"] == "POLL"
    assert default_presence_policy("GATEWAY")["mode"] == "GATEWAY"
    child = resolve_presence_policy(
        protocol="MODBUS_TCP",
        plugin_policy=None,
        gateway_code="GW-001",
    )
    assert child["mode"] == "GATEWAY_CHILD"


async def test_plugin_upload_validation_and_toggle(
    iot_env: tuple[httpx.AsyncClient, async_sessionmaker[AsyncSession]],
) -> None:
    client, _ = iot_env

    # Invalid plugin missing decode() must be rejected
    bad_zip = _build_plugin_zip(
        plugin_code="bad-plugin",
        protocol="HTTP",
        name="缺少解码方法",
        include_decode=False,
    )
    r_bad = await client.post(
        "/api/v1/iot/plugins/upload",
        data={"name": "缺少解码方法", "version": "1.0.0", "protocol": "HTTP"},
        files={"file": ("bad.zip", bad_zip, "application/zip")},
    )
    assert r_bad.status_code == 400

    # Valid MODBUS_TCP plugin succeeds
    modbus_zip = _build_plugin_zip(
        plugin_code="test-modbus",
        protocol="MODBUS_TCP",
        name="Modbus 测试驱动",
    )
    r_ok = await client.post(
        "/api/v1/iot/plugins/upload",
        data={"name": "Modbus 测试驱动", "version": "1.0.0", "protocol": "MODBUS_TCP"},
        files={"file": ("test-modbus.zip", modbus_zip, "application/zip")},
    )
    assert r_ok.status_code == 201, r_ok.text
    plugin = r_ok.json()
    assert plugin["status"] == "ENABLED"

    # Toggle to DISABLED -> ingest must return 404
    r_off = await client.post(f"/api/v1/iot/plugins/{plugin['id']}/toggle")
    assert r_off.status_code == 200
    assert r_off.json()["status"] == "DISABLED"

    r_ingest_off = await client.post(
        "/api/v1/iot/plugins/test-modbus/ingest",
        json={"sn": "NONE", "data": {"temp": 20}},
    )
    assert r_ingest_off.status_code == 404

    # Toggle back to ENABLED -> ingest works
    r_on = await client.post(f"/api/v1/iot/plugins/{plugin['id']}/toggle")
    assert r_on.status_code == 200
    assert r_on.json()["status"] == "ENABLED"


async def test_full_tsl_protocols_events_services_and_state_transitions(
    iot_env: tuple[httpx.AsyncClient, async_sessionmaker[AsyncSession]],
) -> None:
    client, session_factory = iot_env

    # 1. Upload two distinct protocol plugins: MODBUS_TCP & HTTP
    for code, proto, label in [
        ("modbus-v1", "MODBUS_TCP", "Modbus 工业驱动"),
        ("http-v1", "HTTP", "HTTP 心跳驱动"),
    ]:
        zp = _build_plugin_zip(plugin_code=code, protocol=proto, name=label)
        res = await client.post(
            "/api/v1/iot/plugins/upload",
            data={"name": label, "version": "1.0.0", "protocol": proto},
            files={"file": (f"{code}.zip", zp, "application/zip")},
        )
        assert res.status_code == 201, res.text
        if code == "modbus-v1":
            modbus_plugin_id = res.json()["id"]
        else:
            http_plugin_id = res.json()["id"]

    # 2. Create rich TSL product (properties: float/int/bool/string/enum/struct, events, services)
    tsl_schema: dict[str, Any] = {
        "properties": [
            {
                "code": "temperature",
                "name": "环境温度",
                "data_type": "float",
                "unit": "°C",
                "access": "r",
                "min": -10,
                "max": 40,
                "step": 0.1,
                "required": True,
            },
            {
                "code": "humidity",
                "name": "相对湿度",
                "data_type": "int",
                "unit": "%",
                "access": "r",
                "min": 0,
                "max": 85,
            },
            {
                "code": "relay_on",
                "name": "继电器开关",
                "data_type": "bool",
                "access": "rw",
            },
            {
                "code": "firmware",
                "name": "固件版本",
                "data_type": "string",
                "access": "r",
            },
            {
                "code": "work_mode",
                "name": "工作模式",
                "data_type": "enum",
                "access": "rw",
                "enum_specs": [
                    {"value": "0", "label": "节能"},
                    {"value": "1", "label": "标准"},
                ],
            },
            {
                "code": "geo",
                "name": "位置坐标",
                "data_type": "struct",
                "specs": [
                    {"code": "lng", "name": "经度", "data_type": "float"},
                    {"code": "lat", "name": "纬度", "data_type": "float"},
                ],
            },
        ],
        "events": [
            {
                "code": "high_temp_alarm",
                "name": "高温越限告警",
                "level": "WARN",
                "output_params": [
                    {"code": "temperature", "name": "当前温度", "data_type": "float", "unit": "°C"}
                ],
            },
            {
                "code": "device_fault",
                "name": "硬件故障",
                "level": "ERROR",
                "output_params": [
                    {"code": "err_code", "name": "错误码", "data_type": "string"}
                ],
            },
        ],
        "services": [
            {
                "code": "set_interval",
                "name": "设置上报周期",
                "call_type": "sync",
                "input_params": [
                    {"code": "seconds", "name": "周期(秒)", "data_type": "int", "required": True}
                ],
                "output_params": [{"code": "ok", "name": "结果", "data_type": "bool"}],
            },
            {
                "code": "reboot",
                "name": "远程重启",
                "call_type": "async",
                "input_params": [],
                "output_params": [],
            },
        ],
    }

    r_prod = await client.post(
        "/api/v1/iot/products",
        json={
            "product_code": "env-station-tsl",
            "name": "环境监测站（全类型TSL）",
            "category": "SENSOR",
            "plugin_id": modbus_plugin_id,
            "tsl_schema": tsl_schema,
        },
    )
    assert r_prod.status_code == 201, r_prod.text
    prod_id = r_prod.json()["id"]

    # Update product TSL description
    r_upd = await client.put(
        f"/api/v1/iot/products/{prod_id}",
        json={"name": "环境监测站（全类型TSL-v2）", "plugin_id": modbus_plugin_id, "tsl_schema": tsl_schema},
    )
    assert r_upd.status_code == 200
    assert r_upd.json()["name"] == "环境监测站（全类型TSL-v2）"

    # 3. Create devices for Tenant A & Tenant B
    r_dev_a = await client.post(
        "/api/v1/iot/devices",
        json={
            "tenant_id": "tenant-a",
            "product_id": prod_id,
            "device_code": "MODBUS-001",
            "name": "一号站 Modbus",
            "category": "SENSOR",
            "protocol": "MODBUS_TCP",
            "location": "A区",
        },
    )
    assert r_dev_a.status_code == 201, r_dev_a.text
    dev_a_id = r_dev_a.json()["id"]

    r_dev_b = await client.post(
        "/api/v1/iot/devices",
        json={
            "tenant_id": "tenant-b",
            "product_id": prod_id,
            "device_code": "HTTP-001",
            "name": "二号站 HTTP",
            "category": "SENSOR",
            "protocol": "HTTP",
            "location": "B区",
        },
    )
    assert r_dev_b.status_code == 201, r_dev_b.text
    dev_b_id = r_dev_b.json()["id"]
    assert http_plugin_id

    # Verify detail API returns full TSL events & services
    r_detail = await client.get(f"/api/v1/iot/devices/{dev_a_id}")
    assert r_detail.status_code == 200
    detail = r_detail.json()
    assert len(detail["events"]) == 2
    assert len(detail["services"]) == 2

    # 4. Ingest via MODBUS_TCP plugin: NORMAL telemetry -> ONLINE
    r_norm = await client.post(
        "/api/v1/iot/plugins/modbus-v1/ingest",
        headers={"X-Tenant-Id": "tenant-a"},
        json={
            "sn": "MODBUS-001",
            "data": {
                "temperature": 25.5,
                "humidity": 55,
                "relay_on": True,
                "firmware": "v2.1.0",
                "work_mode": "1",
            },
        },
    )
    assert r_norm.status_code == 200, r_norm.text
    assert r_norm.json()["metrics_written"] == 5
    assert r_norm.json()["alarms"] == 0
    await iot_main._batch_writer.flush_once()

    # Cross-tenant spoofing guard: Tenant A cannot write to Tenant B's device
    r_spoof = await client.post(
        "/api/v1/iot/plugins/http-v1/ingest",
        headers={"X-Tenant-Id": "tenant-a"},
        json={"sn": "HTTP-001", "data": {"temperature": 22}},
    )
    assert r_spoof.status_code == 200
    assert r_spoof.json()["rejected_cross_tenant"] == 1

    # 5. State transition: ONLINE -> ALARM (property > max + explicit ERROR event)
    r_alarm = await client.post(
        "/api/v1/iot/plugins/modbus-v1/ingest",
        headers={"X-Tenant-Id": "tenant-a"},
        json={
            "sn": "MODBUS-001",
            "data": {"temperature": 48.0, "humidity": 90},
            "events": [{"code": "device_fault", "params": {"err_code": "E-501"}}],
        },
    )
    assert r_alarm.status_code == 200, r_alarm.text
    assert r_alarm.json()["alarms"] >= 2
    await iot_main._batch_writer.flush_once()

    r_dev_state = await client.get(f"/api/v1/iot/devices/{dev_a_id}")
    assert r_dev_state.json()["status"] == "ONLINE"
    assert r_dev_state.json()["alarm_active"] is True
    assert r_dev_state.json()["shadow_reported"]["temperature"] == 48.0

    # Events recorded & queryable
    r_ev = await client.get(f"/api/v1/iot/devices/{dev_a_id}/events")
    assert r_ev.status_code == 200
    event_codes = {item["event_code"] for item in r_ev.json()["items"]}
    assert "device_fault" in event_codes

    # 6. State transition: ALARM -> NORMAL (back to normal range, stays ONLINE)
    r_rec = await client.post(
        "/api/v1/iot/plugins/modbus-v1/ingest",
        json={"sn": "MODBUS-001", "data": {"temperature": 24.0, "humidity": 50}},
    )
    assert r_rec.status_code == 200
    await iot_main._batch_writer.flush_once()
    r_dev_state = await client.get(f"/api/v1/iot/devices/{dev_a_id}")
    assert r_dev_state.json()["status"] == "ONLINE"
    assert r_dev_state.json()["alarm_active"] is False

    # 7. State transition: NORMAL -> ALARM (below min threshold via telemetry endpoint)
    r_low = await client.post(
        f"/api/v1/iot/devices/{dev_a_id}/telemetry",
        json={"metric_key": "temperature", "metric_value": "-15.5", "unit": "°C", "is_alarm": True},
    )
    assert r_low.status_code == 201
    r_low_state = (await client.get(f"/api/v1/iot/devices/{dev_a_id}")).json()
    assert r_low_state["status"] == "ONLINE"
    assert r_low_state["alarm_active"] is True

    # 8. State transition: ONLINE -> OFFLINE via presence timeout sweep, then ONLINE on new report
    async with session_factory() as session:
        dev_b = (
            await session.execute(select(IoTDevice).where(IoTDevice.id == dev_b_id))
        ).scalar_one()
        dev_b.status = "ONLINE"
        dev_b.last_seen_at = datetime.now(UTC) - timedelta(hours=2)
        await session.commit()

    r_sweep = await client.post("/api/v1/iot/presence/sweep")
    assert r_sweep.status_code == 200
    assert (await client.get(f"/api/v1/iot/devices/{dev_b_id}")).json()["status"] == "OFFLINE"

    r_http_back = await client.post(
        "/api/v1/iot/plugins/http-v1/ingest",
        json={"sn": "HTTP-001", "data": {"temperature": 21.0}},
    )
    assert r_http_back.status_code == 200
    await iot_main._batch_writer.flush_once()
    assert (await client.get(f"/api/v1/iot/devices/{dev_b_id}")).json()["status"] == "ONLINE"

    # 9. Services: 404 unknown, 422 missing required param, 200 valid sync & async
    r_svc_404 = await client.post(
        f"/api/v1/iot/devices/{dev_a_id}/services/invoke",
        json={"service_code": "non_existent", "params": {}},
    )
    assert r_svc_404.status_code == 404

    r_svc_422 = await client.post(
        f"/api/v1/iot/devices/{dev_a_id}/services/invoke",
        json={"service_code": "set_interval", "params": {}},
    )
    assert r_svc_422.status_code == 422

    r_svc_ok = await client.post(
        f"/api/v1/iot/devices/{dev_a_id}/services/invoke",
        json={"service_code": "set_interval", "params": {"seconds": 30}},
    )
    assert r_svc_ok.status_code == 200, r_svc_ok.text
    svc_data = r_svc_ok.json()
    assert svc_data["call_type"] == "sync"
    assert svc_data["result"]["ok"] is True
    assert svc_data["result"]["protocol_payload"]["protocol"] == "MODBUS_TCP"

    r_svc_async = await client.post(
        f"/api/v1/iot/devices/{dev_a_id}/services/invoke",
        json={"service_code": "reboot", "params": {}},
    )
    assert r_svc_async.status_code == 200
    assert r_svc_async.json()["call_type"] == "async"

    r_calls = await client.get(f"/api/v1/iot/devices/{dev_a_id}/service-calls")
    assert r_calls.status_code == 200
    assert r_calls.json()["total"] == 2

    # 10. Verify MQTT worker message handler updates shadow & alarm_state
    await iot_main._handle_mqtt_message(
        "tian/MODBUS-001/telemetry",
        {"temperature": 45.0, "humidity": 60},
    )
    r_after_mqtt = await client.get(f"/api/v1/iot/devices/{dev_a_id}")
    assert r_after_mqtt.json()["status"] == "ONLINE"
    assert r_after_mqtt.json()["alarm_active"] is True
    assert r_after_mqtt.json()["shadow_reported"]["temperature"] == 45.0
