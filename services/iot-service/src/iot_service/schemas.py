"""IoT 请求/响应模型与展示组装组件。

从 main.py 拆出（P2 巨型文件拆分）：这里只放纯数据契约（Pydantic 模型）
与无副作用的 ORM 行 → 输出模型组装函数，不依赖 FastAPI 路由、会话或
运行时状态；main.py 负责运行时与路由，并 re-export 这些名字保持兼容。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, TypeVar

from pydantic import BaseModel, Field

from iot_service.models import IoTDevice, IoTDeviceEvent, IoTPlugin, IoTProduct, IoTServiceCall
from iot_service.presence import default_presence_policy

TPageItem = TypeVar("TPageItem")


class PageOut[TPageItem](BaseModel):
    items: list[TPageItem]
    total: int
    page: int
    page_size: int

class PluginOut(BaseModel):
    id: str
    plugin_code: str
    name: str
    version: str
    protocol: str
    entry_point: str
    description: str | None
    config_schema: dict[str, Any]
    presence_policy: dict[str, Any] = Field(default_factory=dict)
    sha256: str | None
    status: str
    error_msg: str | None
    created_at: datetime

class PluginInstanceCreate(BaseModel):
    plugin_id: str
    tenant_id: str | None = None
    name: str = Field(min_length=1, max_length=128)
    config_json: dict[str, Any] = Field(default_factory=dict)

class PluginInstanceOut(BaseModel):
    id: str
    plugin_id: str
    plugin_name: str | None = None
    tenant_id: str | None
    name: str
    config_json: dict[str, Any]
    status: str
    created_at: datetime

class ProductCreate(BaseModel):
    product_code: str = Field(min_length=2, max_length=64)
    name: str = Field(min_length=1, max_length=128)
    category: str = Field(default="SENSOR", max_length=64)
    plugin_id: str | None = None
    presence_timeout_sec: int | None = Field(default=None, ge=10, le=86400)
    report_interval_sec: int | None = Field(default=None, ge=5, le=86400)
    tsl_schema: dict[str, Any] = Field(
        default_factory=lambda: {"properties": [], "events": [], "services": []}
    )

class ProductUpdate(BaseModel):
    name: str | None = None
    category: str | None = None
    plugin_id: str | None = None
    presence_timeout_sec: int | None = Field(default=None, ge=10, le=86400)
    report_interval_sec: int | None = Field(default=None, ge=5, le=86400)
    tsl_schema: dict[str, Any] | None = None
    status: str | None = None

class ProductOut(BaseModel):
    id: str
    product_code: str
    name: str
    category: str
    plugin_id: str | None
    plugin_name: str | None = None
    tsl_schema: dict[str, Any]
    presence_timeout_sec: int | None = None
    report_interval_sec: int | None = None
    status: str
    created_at: datetime

class DeviceCreate(BaseModel):
    tenant_id: str | None = None
    product_id: str | None = None
    plugin_instance_id: str | None = None
    device_code: str = Field(min_length=2, max_length=64)
    name: str = Field(min_length=1, max_length=128)
    category: str = Field(default="SENSOR", max_length=64)
    protocol: str = Field(default="MQTT", max_length=32)
    location: str | None = Field(default=None, max_length=200)
    gateway_code: str | None = Field(default=None, max_length=64)
    meta_json: dict[str, Any] = Field(default_factory=dict)

class DeviceUpdate(BaseModel):
    name: str | None = None
    category: str | None = None
    protocol: str | None = None
    location: str | None = None
    status: str | None = None
    is_enabled: bool | None = None
    product_id: str | None = None

class DeviceListItem(BaseModel):
    id: str
    tenant_id: str | None
    product_id: str | None
    plugin_instance_id: str | None
    device_code: str
    name: str
    category: str
    protocol: str
    location: str | None
    gateway_code: str | None = None
    status: str
    online_status: str = "OFFLINE"
    alarm_active: bool = False
    is_enabled: bool
    last_seen_at: datetime | None
    created_at: datetime

class DeviceOut(DeviceListItem):
    shadow_reported: dict[str, Any]
    meta_json: dict[str, Any]

class ShadowItemOut(BaseModel):
    key: str
    label: str
    value: Any
    display_value: str
    unit: str | None = None

class DeviceDetailOut(DeviceOut):
    product_name: str | None = None
    shadow_items: list[ShadowItemOut]
    events: list[dict[str, Any]] = Field(default_factory=list)
    services: list[dict[str, Any]] = Field(default_factory=list)

class ServiceInvokeIn(BaseModel):
    service_code: str = Field(min_length=1, max_length=64)
    params: dict[str, Any] = Field(default_factory=dict)

class ServiceCallOut(BaseModel):
    id: str
    device_id: str
    service_code: str
    service_name: str
    call_type: str
    params: dict[str, Any]
    result: dict[str, Any]
    status: str
    created_at: datetime

class DeviceEventIn(BaseModel):
    event_code: str = Field(min_length=1, max_length=64)
    params: dict[str, Any] = Field(default_factory=dict)

class EventParamOut(BaseModel):
    key: str
    label: str
    value: Any
    display_value: str
    unit: str | None = None

class DeviceEventOut(BaseModel):
    id: str
    device_id: str
    event_code: str
    event_name: str
    level: str
    params: dict[str, Any]
    param_items: list[EventParamOut]
    recorded_at: datetime

class TelemetryIn(BaseModel):
    metric_key: str = Field(min_length=1, max_length=64)
    metric_value: str = Field(min_length=1, max_length=128)
    unit: str | None = Field(default=None, max_length=32)
    is_alarm: bool = False
    payload_json: dict[str, Any] = Field(default_factory=dict)

class TelemetryOut(BaseModel):
    id: str
    device_id: str
    device_code: str | None = None
    device_name: str | None = None
    metric_key: str
    metric_label: str | None = None
    metric_value: str
    unit: str | None
    is_alarm: bool
    payload_json: dict[str, Any]
    recorded_at: datetime

class MqttTestPayload(BaseModel):
    device_code: str = Field(default="IOT-TEMP-001")
    payload: dict[str, Any] = Field(default_factory=lambda: {"temperature": 43.2, "humidity": 68})

def plugin_out(p: IoTPlugin) -> PluginOut:
    return PluginOut(
        id=p.id,
        plugin_code=p.plugin_code,
        name=p.name,
        version=p.version,
        protocol=p.protocol,
        entry_point=p.entry_point,
        description=p.description,
        config_schema=p.config_schema or {},
        presence_policy=p.presence_policy or default_presence_policy(p.protocol),
        sha256=p.sha256,
        status=p.status,
        error_msg=p.error_msg,
        created_at=p.created_at,
    )

def product_out(row: IoTProduct, plugin_name: str | None) -> ProductOut:
    return ProductOut(
        id=row.id,
        product_code=row.product_code,
        name=row.name,
        category=row.category,
        plugin_id=row.plugin_id,
        plugin_name=plugin_name,
        tsl_schema=row.tsl_schema or {"properties": [], "events": [], "services": []},
        presence_timeout_sec=row.presence_timeout_sec,
        report_interval_sec=row.report_interval_sec,
        status=row.status,
        created_at=row.created_at,
    )

def dev_list_item(d: IoTDevice) -> DeviceListItem:
    return DeviceListItem(
        id=d.id,
        tenant_id=d.tenant_id,
        product_id=d.product_id,
        plugin_instance_id=d.plugin_instance_id,
        device_code=d.device_code,
        name=d.name,
        category=d.category,
        protocol=d.protocol,
        location=d.location,
        gateway_code=d.gateway_code,
        status=d.online_status or d.status,
        online_status=d.online_status or "OFFLINE",
        alarm_active=bool(d.alarm_active),
        is_enabled=d.is_enabled,
        last_seen_at=d.last_seen_at,
        created_at=d.created_at,
    )

def dev_out(d: IoTDevice) -> DeviceOut:
    item = dev_list_item(d)
    return DeviceOut(
        **item.model_dump(),
        shadow_reported=d.shadow_reported or {},
        meta_json=d.meta_json or {},
    )

SHADOW_FALLBACKS: dict[str, tuple[str, str | None]] = {
    "temperature": ("温度", "°C"),
    "humidity": ("湿度", "%"),
    "voltage": ("电压", "V"),
    "vibration_rms": ("综合振动", "mm/s"),
    "fault_flag": ("故障标志", None),
    "sample_avg": ("采样均值", None),
    "probe": ("探针标记", None),
    "power_kw": ("功率", "kW"),
    "work_mode": ("工作模式", None),
}

def translate_shadow_items(
    shadow: dict[str, Any] | None, tsl_schema: dict[str, Any] | None
) -> list[ShadowItemOut]:
    props = {
        str(prop.get("code")): prop
        for prop in (tsl_schema or {}).get("properties") or []
        if isinstance(prop, dict) and prop.get("code")
    }
    items: list[ShadowItemOut] = []
    for key, value in (shadow or {}).items():
        spec = props.get(str(key), {})
        fallback_label, fallback_unit = SHADOW_FALLBACKS.get(str(key), (str(key), None))
        label = str(spec.get("name") or fallback_label)
        unit = spec.get("unit") or fallback_unit
        display = "" if value is None else str(value)
        if str(spec.get("data_type") or "") == "enum":
            for option in spec.get("enum_specs") or []:
                if not isinstance(option, dict):
                    continue
                if str(option.get("value")) == str(value):
                    display = str(option.get("label") or option.get("name") or value)
                    break
        items.append(
            ShadowItemOut(
                key=str(key),
                label=label,
                value=value,
                display_value=display,
                unit=str(unit) if unit else None,
            )
        )
    return items

def tsl_events(schema: dict[str, Any] | None) -> list[dict[str, Any]]:
    return [
        item for item in (schema or {}).get("events") or [] if isinstance(item, dict) and item.get("code")
    ]

def tsl_services(schema: dict[str, Any] | None) -> list[dict[str, Any]]:
    return [
        item for item in (schema or {}).get("services") or [] if isinstance(item, dict) and item.get("code")
    ]

def translate_param_items(
    params: dict[str, Any] | None, specs: list[dict[str, Any]] | None
) -> list[EventParamOut]:
    spec_map = {
        str(item.get("code")): item for item in specs or [] if isinstance(item, dict) and item.get("code")
    }
    items: list[EventParamOut] = []
    for key, value in (params or {}).items():
        spec = spec_map.get(str(key), {})
        items.append(
            EventParamOut(
                key=str(key),
                label=str(spec.get("name") or key),
                value=value,
                display_value="" if value is None else str(value),
                unit=str(spec.get("unit")) if spec.get("unit") else None,
            )
        )
    return items

def event_out(row: IoTDeviceEvent, specs: list[dict[str, Any]] | None = None) -> DeviceEventOut:
    return DeviceEventOut(
        id=row.id,
        device_id=row.device_id,
        event_code=row.event_code,
        event_name=row.event_name,
        level=row.level,
        params=row.params_json or {},
        param_items=translate_param_items(row.params_json, specs),
        recorded_at=row.recorded_at,
    )

def service_call_out(row: IoTServiceCall) -> ServiceCallOut:
    return ServiceCallOut(
        id=row.id,
        device_id=row.device_id,
        service_code=row.service_code,
        service_name=row.service_name,
        call_type=row.call_type,
        params=row.params_json or {},
        result=row.result_json or {},
        status=row.status,
        created_at=row.created_at,
    )
