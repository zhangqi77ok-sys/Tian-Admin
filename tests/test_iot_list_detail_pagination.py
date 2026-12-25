"""IoT list pagination, list payload without shadow, and translated device detail."""

from __future__ import annotations

from collections.abc import AsyncIterator

import httpx
import pytest
from iot_service.main import app, get_session
from iot_service.models import IoTBase, IoTDevice, IoTPlugin, IoTProduct, IoTTelemetry
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine


@pytest.fixture
async def iot_client() -> AsyncIterator[httpx.AsyncClient]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(IoTBase.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    async with session_factory() as session:
        plugin = IoTPlugin(
            plugin_code="builtin-mqtt-json",
            name="内置 MQTT",
            version="1.0.0",
            protocol="MQTT",
            entry_point="driver:MqttJsonDriver",
            status="ENABLED",
        )
        session.add(plugin)
        await session.flush()
        product = IoTProduct(
            product_code="ths-01",
            name="温湿度传感器",
            plugin_id=plugin.id,
            tsl_schema={
                "properties": [
                    {"code": "temperature", "name": "环境温度", "data_type": "float", "unit": "°C"},
                    {"code": "humidity", "name": "相对湿度", "data_type": "float", "unit": "%"},
                    {
                        "code": "work_mode",
                        "name": "工作模式",
                        "data_type": "enum",
                        "enum_specs": [
                            {"value": "1", "label": "标准"},
                            {"value": "2", "label": "高频采样"},
                        ],
                    },
                ],
                "events": [
                    {
                        "code": "high_temp_alarm",
                        "name": "高温越限告警",
                        "level": "WARN",
                        "output_params": [
                            {"code": "current_temp", "name": "当前温度", "data_type": "float", "unit": "°C"}
                        ],
                    }
                ],
                "services": [
                    {
                        "code": "set_interval",
                        "name": "设置上报周期",
                        "call_type": "sync",
                        "input_params": [
                            {
                                "code": "seconds",
                                "name": "周期(秒)",
                                "data_type": "int",
                                "unit": "s",
                                "required": True,
                            }
                        ],
                        "output_params": [{"code": "ok", "name": "是否成功", "data_type": "bool"}],
                    },
                    {
                        "code": "reboot",
                        "name": "远程重启",
                        "call_type": "async",
                        "input_params": [],
                        "output_params": [],
                    },
                ],
            },
        )
        session.add(product)
        await session.flush()
        devices = [
            IoTDevice(
                product_id=product.id,
                device_code=f"DEV-{idx:03d}",
                name=f"测试设备{idx}",
                protocol="MQTT",
                location=f"车间{idx}",
                status="ONLINE",
                shadow_reported={
                    "temperature": "23.4",
                    "humidity": "52",
                    "work_mode": "1",
                    "fault_flag": 0,
                },
            )
            for idx in range(1, 13)
        ]
        session.add_all(devices)
        await session.flush()
        session.add(
            IoTTelemetry(
                device_id=devices[0].id,
                metric_key="temperature",
                metric_value="23.4",
                unit="°C",
            )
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


async def test_device_list_is_paged_and_omits_shadow(iot_client: httpx.AsyncClient) -> None:
    resp = await iot_client.get("/api/v1/iot/devices", params={"page": 1, "page_size": 10})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert isinstance(body, dict)
    assert body["total"] == 12
    assert body["page"] == 1
    assert body["page_size"] == 10
    assert len(body["items"]) == 10
    assert all("shadow_reported" not in item for item in body["items"])

    page2 = await iot_client.get("/api/v1/iot/devices", params={"page": 2, "page_size": 10})
    assert page2.status_code == 200
    assert len(page2.json()["items"]) == 2
    page1_ids = {item["id"] for item in body["items"]}
    page2_ids = {item["id"] for item in page2.json()["items"]}
    assert page1_ids.isdisjoint(page2_ids)


async def test_device_detail_translates_shadow_properties(iot_client: httpx.AsyncClient) -> None:
    listed = await iot_client.get("/api/v1/iot/devices", params={"page": 1, "page_size": 1})
    device_id = listed.json()["items"][0]["id"]
    detail = await iot_client.get(f"/api/v1/iot/devices/{device_id}")
    assert detail.status_code == 200, detail.text
    body = detail.json()
    labels = {item["key"]: item for item in body["shadow_items"]}
    assert labels["temperature"]["label"] == "环境温度"
    assert labels["temperature"]["unit"] == "°C"
    assert labels["humidity"]["label"] == "相对湿度"
    assert labels["work_mode"]["label"] == "工作模式"
    assert labels["work_mode"]["display_value"] == "标准"
    assert labels["fault_flag"]["label"] == "故障标志"


async def test_create_plugin_requires_form_metadata_and_package(
    iot_client: httpx.AsyncClient, tmp_path, monkeypatch
) -> None:
    from iot_service.plugin_runtime import build_sample_plugin_zip

    monkeypatch.setenv("IOT_PLUGIN_DIR", str(tmp_path))
    missing = await iot_client.post("/api/v1/iot/plugins/upload", data={"name": "现场驱动"})
    assert missing.status_code in {400, 422}

    created = await iot_client.post(
        "/api/v1/iot/plugins/upload",
        data={
            "name": "现场 Modbus 驱动",
            "version": "2.1.0",
            "protocol": "MODBUS_TCP",
            "plugin_code": "site-modbus",
            "description": "现场上传的协议插件",
        },
        files={"file": ("demo-modbus-sim-1.0.0.zip", build_sample_plugin_zip(), "application/zip")},
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["name"] == "现场 Modbus 驱动"
    assert body["version"] == "2.1.0"
    assert body["protocol"] == "MODBUS_TCP"
    assert body["plugin_code"] == "site-modbus"


async def test_plugin_product_and_telemetry_lists_are_paged(iot_client: httpx.AsyncClient) -> None:
    for path in ("/api/v1/iot/plugins", "/api/v1/iot/products", "/api/v1/iot/telemetry"):
        resp = await iot_client.get(path, params={"page": 1, "page_size": 10})
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert isinstance(body, dict), path
        assert "items" in body and "total" in body
        assert body["page"] == 1
        assert body["page_size"] == 10
        assert isinstance(body["items"], list)


async def test_device_detail_exposes_tsl_events_and_services(iot_client: httpx.AsyncClient) -> None:
    listed = await iot_client.get("/api/v1/iot/devices", params={"page": 1, "page_size": 1})
    device_id = listed.json()["items"][0]["id"]
    detail = await iot_client.get(f"/api/v1/iot/devices/{device_id}")
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert [item["code"] for item in body["services"]] == ["set_interval", "reboot"]
    assert body["services"][0]["name"] == "设置上报周期"
    assert [item["code"] for item in body["events"]] == ["high_temp_alarm"]
    assert body["events"][0]["name"] == "高温越限告警"


async def test_invoke_device_service_and_reject_unknown_or_missing_params(
    iot_client: httpx.AsyncClient,
) -> None:
    listed = await iot_client.get("/api/v1/iot/devices", params={"page": 1, "page_size": 1})
    device_id = listed.json()["items"][0]["id"]

    missing = await iot_client.post(
        f"/api/v1/iot/devices/{device_id}/services/invoke",
        json={"service_code": "set_interval", "params": {}},
    )
    assert missing.status_code == 422, missing.text

    unknown = await iot_client.post(
        f"/api/v1/iot/devices/{device_id}/services/invoke",
        json={"service_code": "not_defined", "params": {}},
    )
    assert unknown.status_code == 404, unknown.text

    invoked = await iot_client.post(
        f"/api/v1/iot/devices/{device_id}/services/invoke",
        json={"service_code": "set_interval", "params": {"seconds": 15}},
    )
    assert invoked.status_code == 200, invoked.text
    body = invoked.json()
    assert body["service_code"] == "set_interval"
    assert body["service_name"] == "设置上报周期"
    assert body["status"] in {"ACCEPTED", "SENT"}
    assert body["result"]["ok"] is True
    assert body["result"]["protocol_payload"]["service"] == "set_interval"
    assert body["result"]["protocol_payload"]["params"]["seconds"] == 15

    calls = await iot_client.get(
        f"/api/v1/iot/devices/{device_id}/service-calls",
        params={"page": 1, "page_size": 10},
    )
    assert calls.status_code == 200, calls.text
    page = calls.json()
    assert page["total"] >= 1
    assert page["items"][0]["service_name"] == "设置上报周期"


async def test_console_cannot_simulate_device_events(iot_client: httpx.AsyncClient) -> None:
    listed = await iot_client.get("/api/v1/iot/devices", params={"page": 1, "page_size": 1})
    device_id = listed.json()["items"][0]["id"]
    created = await iot_client.post(
        f"/api/v1/iot/devices/{device_id}/events",
        json={"event_code": "high_temp_alarm", "params": {"current_temp": 46.2}},
    )
    assert created.status_code in {404, 405}, created.text


async def test_protocol_uplink_records_tsl_events_from_real_payload() -> None:
    from iot_service.main import decode_protocol_uplink, derive_tsl_events

    tsl = {
        "properties": [
            {"code": "temperature", "name": "环境温度", "data_type": "float", "unit": "°C", "max": 40}
        ],
        "events": [
            {
                "code": "high_temp_alarm",
                "name": "高温越限告警",
                "level": "WARN",
                "output_params": [
                    {"code": "current_temp", "name": "当前温度", "data_type": "float", "unit": "°C"}
                ],
            }
        ],
        "services": [],
    }
    decoded = decode_protocol_uplink(
        "builtin-mqtt-json",
        None,
        "driver:MqttJsonDriver",
        {
            "temperature": 46.2,
            "event": {"code": "high_temp_alarm", "params": {"current_temp": 46.2}},
        },
    )
    assert decoded["properties"]["temperature"] == 46.2
    events = derive_tsl_events(tsl, decoded)
    assert events[0]["code"] == "high_temp_alarm"
    assert events[0]["params"]["current_temp"] == 46.2


async def test_service_invoke_encodes_protocol_command(iot_client: httpx.AsyncClient) -> None:
    listed = await iot_client.get("/api/v1/iot/devices", params={"page": 1, "page_size": 1})
    device_id = listed.json()["items"][0]["id"]
    invoked = await iot_client.post(
        f"/api/v1/iot/devices/{device_id}/services/invoke",
        json={"service_code": "reboot", "params": {}},
    )
    assert invoked.status_code == 200, invoked.text
    body = invoked.json()
    assert body["result"]["protocol_payload"]["service"] == "reboot"
    assert body["service_name"] == "远程重启"
