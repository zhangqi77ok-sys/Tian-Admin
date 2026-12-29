"""Standalone FastAPI app for Tian-Admin IoT Microservice (dedicated tian_iot_db)."""

from __future__ import annotations

import asyncio
import os
import time
from collections import OrderedDict
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from email import policy as email_policy
from email.parser import BytesParser
from typing import Any, TypeVar

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import desc, func, insert, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from tian_auth_sdk.governance import install_service_governance
from tian_auth_sdk.context import ActorType
from tian_auth_sdk.pool import pool_kwargs
from tian_auth_sdk.service_auth import (
    enforce_ctx_identity,
    install_service_auth,
    service_auth_required,
)
from sqlalchemy.orm.attributes import flag_modified

from iot_service.models import (
    IoTBase,
    IoTDevice,
    IoTDeviceEvent,
    IoTPlugin,
    IoTPluginInstance,
    IoTProduct,
    IoTServiceCall,
    IoTTelemetry,
)
from iot_service.mqtt_worker import MQTTTelemetryWorker, publish_mqtt_sync
from iot_service.plugin_runtime import (
    build_sample_plugin_zip,
    load_plugin_driver,
    validate_and_save_plugin_zip,
)
from iot_service.presence import default_presence_policy, is_timed_out, resolve_presence_policy

_mqtt_worker: MQTTTelemetryWorker | None = None
TPageItem = TypeVar("TPageItem")


class PageOut[TPageItem](BaseModel):
    items: list[TPageItem]
    total: int
    page: int
    page_size: int


def _resolve_page(
    page: int | None,
    page_size: int | None,
    limit: int | None,
    offset: int | None,
) -> tuple[int, int, int]:
    size = page_size or limit or 10
    size = min(max(size, 1), 100)
    if page is not None:
        current = max(page, 1)
        return current, size, (current - 1) * size
    start = max(offset or 0, 0)
    return (start // size) + 1, size, start


class _IoTMetadataCache:
    """Scalable multi-tenant metadata cache: small plugin/product TTL + bounded lazy LRU for active devices."""

    def __init__(
        self,
        *,
        catalog_ttl_seconds: float = 30.0,
        device_ttl_seconds: float = 60.0,
        max_devices: int = 50_000,
    ) -> None:
        self.catalog_ttl = catalog_ttl_seconds
        self.device_ttl = device_ttl_seconds
        self.max_devices = max_devices
        self._catalog_expires_at = 0.0
        self.plugins: dict[str, tuple[str, str]] = {}  # code -> (package_path, entry_point)
        self.products: dict[str, dict[str, Any]] = {}  # product_id -> tsl_schema
        # device_code -> (device_id, tenant_id, product_id, expires_at)
        self._devices: OrderedDict[str, tuple[str, str | None, str | None, float]] = OrderedDict()
        self._lock = asyncio.Lock()

    def invalidate(self) -> None:
        self._catalog_expires_at = 0.0
        self._devices.clear()

    async def ensure_catalog(self) -> None:
        if time.monotonic() < self._catalog_expires_at:
            return
        async with self._lock:
            if time.monotonic() < self._catalog_expires_at:
                return
            async with SessionLocal() as sess:
                p_rows = (
                    (await sess.execute(select(IoTPlugin).where(IoTPlugin.status == "ENABLED")))
                    .scalars()
                    .all()
                )
                pr_rows = (await sess.execute(select(IoTProduct))).scalars().all()
            self.plugins = {
                p.plugin_code: (p.package_path, p.entry_point) for p in p_rows if p.entry_point
            }
            self.products = {p.id: (p.tsl_schema or {}) for p in pr_rows}
            self._catalog_expires_at = time.monotonic() + self.catalog_ttl

    async def get_devices_batch(self, codes: set[str]) -> dict[str, tuple[str, str | None, str | None]]:
        """Resolve device_code -> (device_id, tenant_id, product_id) via bounded LRU + batched SQL miss fill."""
        now = time.monotonic()
        found: dict[str, tuple[str, str | None, str | None]] = {}
        missing: list[str] = []

        for code in codes:
            entry = self._devices.get(code)
            if entry is not None and entry[3] > now:
                self._devices.move_to_end(code)
                found[code] = (entry[0], entry[1], entry[2])
            else:
                missing.append(code)

        if missing:
            async with SessionLocal() as sess:
                rows = (
                    await sess.execute(
                        select(
                            IoTDevice.device_code,
                            IoTDevice.id,
                            IoTDevice.tenant_id,
                            IoTDevice.product_id,
                        ).where(IoTDevice.device_code.in_(missing))
                    )
                ).all()
            exp = time.monotonic() + self.device_ttl
            for code, dev_id, tenant_id, prod_id in rows:
                self._devices[code] = (dev_id, tenant_id, prod_id, exp)
                self._devices.move_to_end(code)
                found[code] = (dev_id, tenant_id, prod_id)
                if len(self._devices) > self.max_devices:
                    self._devices.popitem(last=False)

        return found


class _TelemetryBatchWriter:
    """Async micro-batch telemetry writer with per-device shadow coalescing (zero row-lock contention)."""

    def __init__(self, *, flush_interval: float = 0.1, max_batch_rows: int = 2000) -> None:
        self.flush_interval = flush_interval
        self.max_batch_rows = max_batch_rows
        self.max_queue_rows = 50_000
        self._rows: list[dict[str, Any]] = []
        self._events: list[dict[str, Any]] = []
        self._shadows: dict[str, tuple[dict[str, Any], str, datetime]] = {}
        self._task: asyncio.Task[None] | None = None
        self._stop = asyncio.Event()
        self.flushed_rows = 0
        self.dropped_backpressure = 0

    def enqueue(
        self,
        telemetry_rows: list[dict[str, Any]],
        shadow_updates: dict[str, tuple[dict[str, Any], str, datetime]],
        event_rows: list[dict[str, Any]] | None = None,
    ) -> None:
        if len(self._rows) >= self.max_queue_rows:
            kept = [r for r in telemetry_rows if r.get("is_alarm")]
            self.dropped_backpressure += len(telemetry_rows) - len(kept)
            self._rows.extend(kept)
        else:
            self._rows.extend(telemetry_rows)
        if event_rows:
            self._events.extend(event_rows)
        for dev_id, (props, st, ts) in shadow_updates.items():
            prev = self._shadows.get(dev_id)
            if prev is None:
                self._shadows[dev_id] = (dict(props), st, ts)
            else:
                merged = prev[0]
                merged.update(props)
                self._shadows[dev_id] = (merged, "ALARM" if st == "ALARM" else prev[1], ts)

    async def flush_once(self) -> int:
        if not self._rows and not self._shadows and not self._events:
            return 0
        rows_batch = self._rows
        self._rows = []
        events_batch = self._events
        self._events = []
        shadows_batch = self._shadows
        self._shadows = {}

        async with SessionLocal() as sess:
            if rows_batch:
                # Chunk bulk Core INSERT to stay comfortably under asyncpg parameter limits
                for i in range(0, len(rows_batch), 1000):
                    await sess.execute(insert(IoTTelemetry), rows_batch[i : i + 1000])
            if events_batch:
                for i in range(0, len(events_batch), 1000):
                    await sess.execute(insert(IoTDeviceEvent), events_batch[i : i + 1000])
            if shadows_batch:
                for dev_id in sorted(shadows_batch.keys()):
                    props, st, ts = shadows_batch[dev_id]
                    alarm_active = st == "ALARM"
                    await sess.execute(
                        update(IoTDevice)
                        .where(IoTDevice.id == dev_id)
                        .values(
                            shadow_reported=props,
                            status="ONLINE",
                            online_status="ONLINE",
                            alarm_active=alarm_active,
                            last_seen_at=ts,
                        )
                    )
            await sess.commit()
        self.flushed_rows += len(rows_batch)
        return len(rows_batch)

    def start(self) -> None:
        if self._task is None:
            self._stop.clear()
            self._task = asyncio.create_task(self._loop(), name="iot-telemetry-batch-writer")

    async def stop(self) -> None:
        self._stop.set()
        if self._task is not None:
            await self._task
            self._task = None
        await self.flush_once()

    async def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                if len(self._rows) >= self.max_batch_rows:
                    await self.flush_once()
                else:
                    try:
                        await asyncio.wait_for(self._stop.wait(), timeout=self.flush_interval)
                    except TimeoutError:
                        pass
                    await self.flush_once()
            except Exception:
                await asyncio.sleep(0.1)


_meta_cache = _IoTMetadataCache(catalog_ttl_seconds=30.0, device_ttl_seconds=60.0, max_devices=50_000)
_batch_writer = _TelemetryBatchWriter(flush_interval=0.1, max_batch_rows=2000)


def _eval_tsl_alarm_from_schema(
    tsl_schema: dict[str, Any] | None, metric_key: str, raw_value: Any
) -> tuple[bool, str | None]:
    if not tsl_schema:
        return False, None
    props = tsl_schema.get("properties") or []
    prop = next((p for p in props if p.get("code") == metric_key), None)
    if not prop:
        return False, None
    unit = prop.get("unit")
    is_alarm = False
    if prop.get("data_type") in ("int", "float"):
        try:
            num = float(raw_value)
            if prop.get("max") is not None and prop.get("max") != "" and num > float(prop["max"]):
                is_alarm = True
            if prop.get("min") is not None and prop.get("min") != "" and num < float(prop["min"]):
                is_alarm = True
        except (TypeError, ValueError):
            pass
    return is_alarm, unit


def _eval_tsl_alarm(product: IoTProduct | None, metric_key: str, raw_value: Any) -> tuple[bool, str | None]:
    """Check reported metric against product TSL property min/max & extract unit."""
    if product is None:
        return False, None
    props = (product.tsl_schema or {}).get("properties") or []
    prop = next((p for p in props if p.get("code") == metric_key), None)
    if not prop:
        return False, None
    unit = prop.get("unit")
    is_alarm = False
    if prop.get("data_type") in ("int", "float"):
        try:
            num = float(raw_value)
            if prop.get("max") is not None and prop.get("max") != "" and num > float(prop["max"]):
                is_alarm = True
            if prop.get("min") is not None and prop.get("min") != "" and num < float(prop["min"]):
                is_alarm = True
        except (TypeError, ValueError):
            pass
    return is_alarm, unit


async def _handle_mqtt_message(topic: str, payload: dict[str, Any]) -> None:
    parts = topic.strip("/").split("/")
    if len(parts) < 3:
        return
    device_code = parts[1]
    if parts[2] == "status":
        state = str(payload.get("status") or payload.get("state") or "").strip().lower()
        async with SessionLocal() as session:
            dev = (
                await session.execute(select(IoTDevice).where(IoTDevice.device_code == device_code))
            ).scalar_one_or_none()
            if dev is None:
                return
            if state in {"offline", "0", "disconnected"}:
                dev.online_status = "OFFLINE"
                dev.status = "OFFLINE"
            elif state in {"online", "1", "connected"}:
                dev.online_status = "ONLINE"
                dev.status = "ONLINE"
                dev.last_seen_at = datetime.now(UTC)
            await session.commit()
        return
    async with SessionLocal() as session:
        dev = (
            await session.execute(select(IoTDevice).where(IoTDevice.device_code == device_code))
        ).scalar_one_or_none()
        if dev is None:
            return
        prod = await session.get(IoTProduct, dev.product_id) if dev.product_id else None
        plugin_code, package_path, entry_point = await _resolve_product_plugin(session, prod)
        if any(key in payload for key in ("frame_type", "telemetry", "devices", "registers")):
            decoded = decode_protocol_uplink(plugin_code, package_path, entry_point, payload)
        else:
            decoded = decode_protocol_uplink("builtin-mqtt-json", None, "driver:MqttJsonDriver", payload)
        shadow = dict(dev.shadow_reported or {})
        any_alarm = False
        for k, v in (decoded.get("properties") or {}).items():
            alarm, unit = _eval_tsl_alarm(prod, str(k), v)
            any_alarm = any_alarm or alarm
            shadow[k] = v
            session.add(
                IoTTelemetry(
                    device_id=dev.id,
                    metric_key=str(k),
                    metric_value=str(v),
                    unit=unit,
                    is_alarm=alarm,
                    payload_json={"source": "mqtt", "topic": topic, "plugin": plugin_code, **payload},
                )
            )
        for event in derive_tsl_events(prod.tsl_schema if prod else None, decoded):
            spec = event["spec"]
            session.add(
                IoTDeviceEvent(
                    device_id=dev.id,
                    event_code=event["code"],
                    event_name=str(spec.get("name") or event["code"]),
                    level=str(spec.get("level") or "WARN"),
                    params_json=event.get("params") or {},
                )
            )
            if str(spec.get("level") or "").upper() in {"WARN", "ERROR"}:
                any_alarm = True
        dev.shadow_reported = shadow
        dev.online_status = "ONLINE"
        dev.alarm_active = any_alarm
        dev.status = "ONLINE"
        dev.last_seen_at = datetime.now(UTC)
        await session.commit()


DATABASE_URL = os.getenv(
    "IOT_DATABASE_URL",
    "postgresql+asyncpg://ehs@postgres:5432/tian_iot_db",
)

# 连接池统一口径：此前 25+35=60 超过 PgBouncer 每库池 40，
# 多出的连接只会排队等超时；现单进程上限 20 与其对齐。
engine = create_async_engine(DATABASE_URL, **pool_kwargs(DATABASE_URL))
SessionLocal = async_sessionmaker(engine, expire_on_commit=False)


async def get_session() -> AsyncIterator[AsyncSession]:
    async with SessionLocal() as session:
        yield session


def _parse_multipart_form(
    content_type_header: str, body: bytes
) -> tuple[dict[str, str], tuple[str, bytes] | None]:
    raw = f"Content-Type: {content_type_header}\r\nMIME-Version: 1.0\r\n\r\n".encode("latin-1") + body
    msg = BytesParser(policy=email_policy.default).parsebytes(raw)
    fields: dict[str, str] = {}
    file_part: tuple[str, bytes] | None = None
    if msg.is_multipart():
        for part in msg.iter_parts():
            name = part.get_param("name", header="content-disposition")
            filename = part.get_filename()
            if name == "file" and filename is not None:
                file_part = (filename, part.get_payload(decode=True) or b"")
            elif name:
                payload = part.get_payload(decode=True) or b""
                fields[str(name)] = payload.decode("utf-8", errors="replace").strip()
    return fields, file_part


def _parse_multipart_file(content_type_header: str, body: bytes) -> tuple[str, bytes] | None:
    _fields, file_part = _parse_multipart_form(content_type_header, body)
    return file_part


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


def _plugin_out(p: IoTPlugin) -> PluginOut:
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


def _dev_list_item(d: IoTDevice) -> DeviceListItem:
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


def _dev_out(d: IoTDevice) -> DeviceOut:
    item = _dev_list_item(d)
    return DeviceOut(
        **item.model_dump(),
        shadow_reported=d.shadow_reported or {},
        meta_json=d.meta_json or {},
    )


_SHADOW_FALLBACKS: dict[str, tuple[str, str | None]] = {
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


def _translate_shadow_items(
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
        fallback_label, fallback_unit = _SHADOW_FALLBACKS.get(str(key), (str(key), None))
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


def _tsl_events(schema: dict[str, Any] | None) -> list[dict[str, Any]]:
    return [
        item for item in (schema or {}).get("events") or [] if isinstance(item, dict) and item.get("code")
    ]


def _tsl_services(schema: dict[str, Any] | None) -> list[dict[str, Any]]:
    return [
        item for item in (schema or {}).get("services") or [] if isinstance(item, dict) and item.get("code")
    ]


def _translate_param_items(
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


async def _load_scoped_device(device_id: str, request: Request, session: AsyncSession) -> IoTDevice:
    """按已验证 ctx 的租户作用域加载设备，跨租户一律按不存在处理。

    X-Tenant-Id 是调用方可任意伪造的请求头，绝不作为作用域依据：
    此前不带或伪造该头即可跨租户读设备、调用服务、看事件。
    """
    dev = await session.get(IoTDevice, device_id)
    if dev is None:
        raise HTTPException(status_code=404, detail="设备不存在")
    scoped_tid = _resolve_iot_tenant_scope(request, None)
    if scoped_tid and dev.tenant_id != scoped_tid:
        raise HTTPException(status_code=404, detail="设备不存在")
    return dev


def _event_out(row: IoTDeviceEvent, specs: list[dict[str, Any]] | None = None) -> DeviceEventOut:
    return DeviceEventOut(
        id=row.id,
        device_id=row.device_id,
        event_code=row.event_code,
        event_name=row.event_name,
        level=row.level,
        params=row.params_json or {},
        param_items=_translate_param_items(row.params_json, specs),
        recorded_at=row.recorded_at,
    )


def decode_protocol_uplink(
    plugin_code: str | None,
    package_path: str | None,
    entry_point: str | None,
    raw_payload: dict[str, Any],
) -> dict[str, Any]:
    driver = load_plugin_driver(package_path, entry_point or "driver:MqttJsonDriver")
    decoded = driver.decode(raw_payload)
    if isinstance(decoded, list):
        decoded = decoded[0] if decoded else {}
    if not isinstance(decoded, dict):
        decoded = {}
    properties = decoded.get("properties")
    if not isinstance(properties, dict):
        properties = {
            key: value
            for key, value in raw_payload.items()
            if key not in {"ts", "timestamp", "sn", "device_code", "event", "events"}
        }
    events = decoded.get("events") if isinstance(decoded.get("events"), list) else []
    if isinstance(raw_payload.get("event"), dict):
        events = [raw_payload["event"], *events]
    if isinstance(raw_payload.get("events"), list):
        events.extend(item for item in raw_payload["events"] if isinstance(item, dict))
    return {
        "plugin_code": plugin_code,
        "device_code": str(decoded.get("device_code") or raw_payload.get("device_code") or ""),
        "properties": properties,
        "events": events,
    }


def derive_tsl_events(tsl_schema: dict[str, Any] | None, decoded: dict[str, Any]) -> list[dict[str, Any]]:
    defined = {str(item.get("code")): item for item in _tsl_events(tsl_schema)}
    found: dict[str, dict[str, Any]] = {}
    for raw in decoded.get("events") or []:
        if not isinstance(raw, dict):
            continue
        code = str(raw.get("code") or raw.get("event_code") or "")
        if code not in defined:
            continue
        params = raw.get("params") if isinstance(raw.get("params"), dict) else {}
        found[code] = {"code": code, "params": params, "spec": defined[code]}
    properties = decoded.get("properties") if isinstance(decoded.get("properties"), dict) else {}
    temp = properties.get("temperature")
    if "high_temp_alarm" in defined and temp is not None:
        alarm, _unit = _eval_tsl_alarm_from_schema(tsl_schema, "temperature", temp)
        if alarm:
            found.setdefault(
                "high_temp_alarm",
                {
                    "code": "high_temp_alarm",
                    "params": {"current_temp": temp},
                    "spec": defined["high_temp_alarm"],
                },
            )
    fault = properties.get("fault_flag")
    if "device_fault" in defined and fault not in (None, 0, "0", False, "false"):
        found.setdefault(
            "device_fault",
            {"code": "device_fault", "params": {"fault_flag": fault}, "spec": defined["device_fault"]},
        )
    return list(found.values())


def encode_protocol_command(
    package_path: str | None,
    entry_point: str | None,
    service_code: str,
    params: dict[str, Any],
) -> dict[str, Any]:
    driver = load_plugin_driver(package_path, entry_point or "driver:MqttJsonDriver")
    encoder = getattr(driver, "encode_command", None)
    if callable(encoder):
        encoded = encoder(service_code, params)
        if isinstance(encoded, dict):
            return encoded
    return {"service": service_code, "params": params}


async def _resolve_product_plugin(
    session: AsyncSession, product: IoTProduct | None
) -> tuple[str | None, str | None, str | None]:
    if product is None or not product.plugin_id:
        return None, None, "driver:MqttJsonDriver"
    plugin = await session.get(IoTPlugin, product.plugin_id)
    if plugin is None:
        return None, None, "driver:MqttJsonDriver"
    entry_point = plugin.entry_point if plugin.package_path else "driver:MqttJsonDriver"
    return plugin.plugin_code, plugin.package_path, entry_point


def _service_call_out(row: IoTServiceCall) -> ServiceCallOut:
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


def _demo_seed_enabled() -> bool:
    """演示设备种子默认关闭，仅显式 AUTO_SEED_DEMO=true 时开启。"""
    return os.getenv("AUTO_SEED_DEMO", "").strip().lower() in {"1", "true", "yes", "on"}


async def _seed_demo_data() -> None:
    async with SessionLocal() as session:
        p_cnt = int((await session.execute(select(func.count(IoTPlugin.id)))).scalar_one())
        if p_cnt == 0:
            builtin = IoTPlugin(
                plugin_code="builtin-mqtt-json",
                name="内置标准 MQTT JSON 驱动",
                version="1.0.0",
                protocol="MQTT",
                entry_point="driver:MqttJsonDriver",
                description="平台内置通用 JSON 报文解析插件，开箱即用。",
                manifest_json={"plugin_code": "builtin-mqtt-json", "version": "1.0.0"},
                config_schema={
                    "type": "object",
                    "properties": {
                        "broker": {"type": "string", "title": "Broker 地址", "default": "mqtt://emqx:1883"},
                        "topic": {"type": "string", "title": "订阅主题", "default": "/tian/+/telemetry"},
                    },
                },
                status="ENABLED",
            )
            session.add(builtin)
            await session.flush()

            prod = IoTProduct(
                product_code="temp-humidity-v1",
                name="智能温湿度传感器（工业标准 TSL）",
                category="SENSOR",
                plugin_id=builtin.id,
                tsl_schema={
                    "properties": [
                        {
                            "code": "temperature",
                            "name": "环境温度",
                            "data_type": "float",
                            "unit": "°C",
                            "access": "r",
                            "min": -20,
                            "max": 40,
                            "step": 0.1,
                            "required": True,
                            "description": "超出 -20°C ~ 40°C 自动触发 TSL 告警",
                        },
                        {
                            "code": "humidity",
                            "name": "相对湿度",
                            "data_type": "float",
                            "unit": "%",
                            "access": "r",
                            "min": 0,
                            "max": 85,
                            "step": 1,
                            "required": True,
                            "description": "高于 85% 自动触发高湿告警",
                        },
                        {
                            "code": "work_mode",
                            "name": "工作模式",
                            "data_type": "enum",
                            "access": "rw",
                            "enum_specs": [
                                {"value": "0", "label": "节能"},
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
                            "description": "温度超过阈值触发",
                            "output_params": [
                                {
                                    "code": "current_temp",
                                    "name": "当前温度",
                                    "data_type": "float",
                                    "unit": "°C",
                                }
                            ],
                        },
                    ],
                    "services": [
                        {
                            "code": "set_interval",
                            "name": "设置上报周期",
                            "call_type": "sync",
                            "description": "动态下发设备采样间隔",
                            "input_params": [
                                {"code": "seconds", "name": "周期(秒)", "data_type": "int", "unit": "s"}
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
            session.add(prod)
            await session.flush()

            d_cnt = int((await session.execute(select(func.count(IoTDevice.id)))).scalar_one())
            if d_cnt == 0:
                now = datetime.now(UTC)
                d1 = IoTDevice(
                    product_id=prod.id,
                    device_code="IOT-TEMP-001",
                    name="1号机房温湿度传感器",
                    category="SENSOR",
                    protocol="MQTT",
                    location="A栋 2F 核心机房",
                    status="ONLINE",
                    shadow_reported={"temperature": "23.4", "humidity": "52"},
                    last_seen_at=now,
                )
                d2 = IoTDevice(
                    device_code="IOT-PWR-002",
                    name="总配电智能电表",
                    category="METER",
                    protocol="MODBUS_TCP",
                    location="地下室 配电间",
                    status="ONLINE",
                    shadow_reported={"power_kw": "148.6"},
                    last_seen_at=now,
                )
                session.add_all([d1, d2])
                await session.flush()
                session.add_all(
                    [
                        IoTTelemetry(
                            device_id=d1.id, metric_key="temperature", metric_value="23.4", unit="°C"
                        ),
                        IoTTelemetry(device_id=d2.id, metric_key="power_kw", metric_value="148.6", unit="kW"),
                    ]
                )
            await session.commit()


_DEFAULT_OPERABLE_EVENTS = [
    {
        "code": "high_temp_alarm",
        "name": "高温越限告警",
        "level": "WARN",
        "output_params": [{"code": "current_temp", "name": "当前温度", "data_type": "float", "unit": "°C"}],
    },
    {
        "code": "device_fault",
        "name": "设备故障",
        "level": "ERROR",
        "output_params": [{"code": "fault_flag", "name": "故障标志", "data_type": "int"}],
    },
]
_DEFAULT_OPERABLE_SERVICES = [
    {
        "code": "set_interval",
        "name": "设置上报周期",
        "call_type": "sync",
        "input_params": [
            {"code": "seconds", "name": "周期(秒)", "data_type": "int", "unit": "s", "required": True}
        ],
        "output_params": [{"code": "ok", "name": "是否成功", "data_type": "bool"}],
    },
    {"code": "reboot", "name": "远程重启", "call_type": "async", "input_params": [], "output_params": []},
]


async def _ensure_operable_product_tsl() -> None:
    """Fill missing TSL events/services so existing products can be operated from the console."""
    async with SessionLocal() as session:
        products = list((await session.execute(select(IoTProduct))).scalars().all())
        changed = False
        for product in products:
            schema = dict(product.tsl_schema or {})
            events = list(schema.get("events") or [])
            services = list(schema.get("services") or [])
            if events and services:
                continue
            if not events:
                schema["events"] = _DEFAULT_OPERABLE_EVENTS
            if not services:
                schema["services"] = _DEFAULT_OPERABLE_SERVICES
            product.tsl_schema = schema
            flag_modified(product, "tsl_schema")
            changed = True
        if changed:
            await session.commit()


async def _ensure_presence_schema() -> None:
    statements = [
        "ALTER TABLE iot_plugins ADD COLUMN IF NOT EXISTS presence_policy JSONB DEFAULT '{}'::jsonb",
        "ALTER TABLE iot_products ADD COLUMN IF NOT EXISTS presence_timeout_sec INTEGER",
        "ALTER TABLE iot_products ADD COLUMN IF NOT EXISTS report_interval_sec INTEGER",
        "ALTER TABLE iot_devices ADD COLUMN IF NOT EXISTS gateway_code VARCHAR(64)",
        "ALTER TABLE iot_devices ADD COLUMN IF NOT EXISTS online_status VARCHAR(24) DEFAULT 'OFFLINE'",
        "ALTER TABLE iot_devices ADD COLUMN IF NOT EXISTS alarm_active BOOLEAN DEFAULT FALSE",
    ]
    if engine.dialect.name != "postgresql":
        return
    try:
        async with engine.begin() as conn:
            for stmt in statements:
                await conn.execute(text(stmt))
            await conn.execute(
                text(
                    "UPDATE iot_devices SET online_status = CASE "
                    "WHEN status = 'OFFLINE' THEN 'OFFLINE' ELSE 'ONLINE' END "
                    "WHERE online_status IS NULL OR online_status = ''"
                )
            )
            await conn.execute(text("UPDATE iot_devices SET alarm_active = TRUE WHERE status = 'ALARM'"))
            perf_ddls = [
                "CREATE EXTENSION IF NOT EXISTS pg_trgm",
                "CREATE INDEX IF NOT EXISTS ix_iot_telemetry_recorded_id_desc ON iot_telemetry (recorded_at DESC, id DESC)",
                "CREATE INDEX IF NOT EXISTS ix_iot_telemetry_device_recorded_desc ON iot_telemetry (device_id, recorded_at DESC, id DESC)",
                "CREATE INDEX IF NOT EXISTS ix_iot_telemetry_metric_recorded_desc ON iot_telemetry (metric_key, recorded_at DESC, id DESC)",
                "CREATE INDEX IF NOT EXISTS ix_iot_telemetry_alarm_recorded_desc ON iot_telemetry (recorded_at DESC, id DESC) WHERE is_alarm IS TRUE",
                "CREATE INDEX IF NOT EXISTS ix_iot_telemetry_metric_trgm ON iot_telemetry USING gin (metric_key gin_trgm_ops)",
                "CREATE INDEX IF NOT EXISTS ix_iot_devices_created_id_desc ON iot_devices (created_at DESC, id DESC)",
                "CREATE INDEX IF NOT EXISTS ix_iot_devices_online_status ON iot_devices (online_status)",
                "CREATE INDEX IF NOT EXISTS ix_iot_devices_alarm_active ON iot_devices (id) WHERE alarm_active IS TRUE",
                "CREATE INDEX IF NOT EXISTS ix_iot_devices_code_trgm ON iot_devices USING gin (device_code gin_trgm_ops)",
                "CREATE INDEX IF NOT EXISTS ix_iot_devices_name_trgm ON iot_devices USING gin (name gin_trgm_ops)",
                "CREATE INDEX IF NOT EXISTS ix_iot_devices_location_trgm ON iot_devices USING gin (location gin_trgm_ops)",
                "ANALYZE iot_devices",
                "ANALYZE iot_telemetry",
            ]
            for ddl in perf_ddls:
                await conn.execute(text(ddl))
    except Exception as exc:
        msg = str(exc).lower()
        if "must be owner" in msg or "permission denied" in msg or "insufficientprivilege" in msg:
            import logging

            logging.getLogger("iot_service").warning(
                "Skipping startup ALTER TABLE/DDL under non-owner app role: %s", exc
            )
            return
        raise


async def sweep_device_presence(session: AsyncSession) -> dict[str, int]:
    products = {p.id: p for p in (await session.execute(select(IoTProduct))).scalars().all()}
    plugins = {p.id: p for p in (await session.execute(select(IoTPlugin))).scalars().all()}
    # Fetch only lightweight scalar columns (skip JSONB shadow/meta blobs to avoid OOM at 10k+ devices)
    rows = (
        await session.execute(
            select(
                IoTDevice.id,
                IoTDevice.device_code,
                IoTDevice.product_id,
                IoTDevice.protocol,
                IoTDevice.category,
                IoTDevice.gateway_code,
                IoTDevice.online_status,
                IoTDevice.last_seen_at,
            )
        )
    ).all()
    by_code_status: dict[str, str] = {}
    status_updates: dict[str, list[str]] = {"ONLINE": [], "OFFLINE": [], "GATEWAY_OFFLINE": []}
    now = datetime.now(UTC)

    def _policy_for(
        protocol: str,
        product_id: str | None,
        category: str,
        gateway_code: str | None,
    ) -> dict[str, Any]:
        prod = products.get(product_id) if product_id else None
        plugin = plugins.get(prod.plugin_id) if prod and prod.plugin_id else None
        plugin_policy = None
        if plugin is not None:
            plugin_policy = plugin.presence_policy or default_presence_policy(plugin.protocol)
        return resolve_presence_policy(
            protocol=protocol,
            plugin_policy=plugin_policy,
            product_timeout_sec=prod.presence_timeout_sec if prod else None,
            product_interval_sec=prod.report_interval_sec if prod else None,
            category=category,
            gateway_code=gateway_code,
        )

    for did, code, prod_id, proto, cat, gw_code, cur_status, last_seen in rows:
        if gw_code:
            continue
        policy = _policy_for(proto, prod_id, cat, None)
        new_status = "OFFLINE" if is_timed_out(last_seen, int(policy["timeout_sec"]), now) else "ONLINE"
        by_code_status[code] = new_status
        if (cur_status or "") != new_status:
            status_updates[new_status].append(did)

    for did, code, prod_id, proto, cat, gw_code, cur_status, last_seen in rows:
        if not gw_code:
            continue
        policy = _policy_for(proto, prod_id, cat, gw_code)
        gw_status = by_code_status.get(gw_code)
        if gw_status is None or gw_status in {"OFFLINE", "GATEWAY_OFFLINE"}:
            new_status = "GATEWAY_OFFLINE"
        elif is_timed_out(last_seen, int(policy["timeout_sec"]), now):
            new_status = "OFFLINE"
        else:
            new_status = "ONLINE"
        by_code_status[code] = new_status
        if (cur_status or "") != new_status:
            status_updates[new_status].append(did)

    updated = 0
    for target_status, ids in status_updates.items():
        if not ids:
            continue
        updated += len(ids)
        for i in range(0, len(ids), 1000):
            chunk = ids[i : i + 1000]
            await session.execute(
                update(IoTDevice)
                .where(IoTDevice.id.in_(chunk))
                .values(online_status=target_status, status=target_status)
            )
    if updated > 0:
        await session.commit()
    return {"updated": updated}


async def _presence_loop(stop: asyncio.Event) -> None:
    while not stop.is_set():
        try:
            async with SessionLocal() as session:
                await sweep_device_presence(session)
        except Exception:
            pass
        try:
            await asyncio.wait_for(stop.wait(), timeout=15.0)
        except TimeoutError:
            continue


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    global _mqtt_worker
    async with engine.begin() as conn:
        await conn.run_sync(IoTBase.metadata.create_all)
    await _ensure_presence_schema()
    if _demo_seed_enabled():
        await _seed_demo_data()
    await _ensure_operable_product_tsl()
    async with SessionLocal() as session:
        await sweep_device_presence(session)
    _batch_writer.start()
    presence_stop = asyncio.Event()
    presence_task = asyncio.create_task(_presence_loop(presence_stop), name="iot-presence-sweeper")
    if os.getenv("MQTT_ENABLED", "false").lower() == "true":
        _mqtt_worker = MQTTTelemetryWorker(
            host=os.getenv("MQTT_HOST", "mosquitto"),
            port=int(os.getenv("MQTT_PORT", "1883")),
            topic=[
                os.getenv("MQTT_TOPIC", "tian/+/telemetry"),
                os.getenv("MQTT_STATUS_TOPIC", "tian/+/status"),
            ],
            on_message=_handle_mqtt_message,
        )
        _mqtt_worker.start()
    try:
        yield
    finally:
        presence_stop.set()
        presence_task.cancel()
        if _mqtt_worker is not None:
            await _mqtt_worker.stop()
            _mqtt_worker = None
        await _batch_writer.stop()
        await engine.dispose()


app = FastAPI(title="Tian-Admin IoT Microservice", version="0.3.0", lifespan=lifespan)
install_service_governance(app, service_name="iot-service")
install_service_auth(
    app,
    ingest_key_prefixes=("/api/v1/iot/ingest/",),
    # 插件接入是机器网关路径：接入密钥验证通过即系统路径，
    # 无需也不应要求网关持有用户 JWT。
    ingest_key_regexes=(r"^/api/v1/iot/plugins/[^/]+/ingest$",),
)


@app.get("/healthz")
async def healthz() -> dict[str, Any]:
    return {
        "status": "ok",
        "service": "iot-service",
        "database": "tian_iot_db",
        "mqtt_connected": bool(_mqtt_worker and _mqtt_worker.connected),
        "queue_depth": len(_batch_writer._rows),
        "dropped_backpressure": _batch_writer.dropped_backpressure,
    }


@app.get("/readyz")
async def readyz() -> Response:
    from fastapi.responses import JSONResponse

    checks: dict[str, Any] = {
        "queue_depth": len(_batch_writer._rows),
        "dropped_backpressure": _batch_writer.dropped_backpressure,
    }
    ok = True
    try:
        async with SessionLocal() as sess:
            await sess.execute(text("SELECT 1"))
        checks["postgres"] = "ok"
    except Exception as exc:
        checks["postgres"] = f"error: {exc}"
        ok = False
    if os.getenv("MQTT_ENABLED", "false").lower() == "true":
        checks["mqtt"] = "ok" if (_mqtt_worker and _mqtt_worker.connected) else "disconnected"
    if len(_batch_writer._rows) > _batch_writer.max_queue_rows:
        checks["backpressure"] = "overloaded"
        ok = False
    return JSONResponse(
        status_code=200 if ok else 503,
        content={"status": "ready" if ok else "degraded", "service": "iot-service", "checks": checks},
    )


class MqttTestPayload(BaseModel):
    device_code: str = Field(default="IOT-TEMP-001")
    payload: dict[str, Any] = Field(default_factory=lambda: {"temperature": 43.2, "humidity": 68})


@app.post("/api/v1/iot/mqtt/test-publish")
async def mqtt_test_publish(body: MqttTestPayload, request: Request) -> dict[str, Any]:
    # 向任意 device_code 主题发报文是全局运维面，仅平台超管/SYSTEM
    _require_iot_platform_admin(request)
    import asyncio

    host = os.getenv("MQTT_HOST", "mosquitto")
    port = int(os.getenv("MQTT_PORT", "1883"))
    topic = f"tian/{body.device_code}/telemetry"
    await asyncio.to_thread(publish_mqtt_sync, host, port, topic, body.payload)
    return {"published": True, "broker": f"{host}:{port}", "topic": topic, "payload": body.payload}


@app.post("/api/v1/iot/presence/sweep")
async def sweep_presence(
    request: Request, session: AsyncSession = Depends(get_session)
) -> dict[str, int]:
    # 清扫全部租户设备在场状态是全局运维面，仅平台超管/SYSTEM
    _require_iot_platform_admin(request)
    return await sweep_device_presence(session)


# 汇总缓存按租户作用域分键：全平台一份缓存会把他租户计数串给本租户
_SUMMARY_CACHE: dict[str | None, tuple[float, dict[str, int]]] = {}
_TELEMETRY_TOTAL_CACHE: tuple[float, int] | None = None


def _invalidate_iot_count_caches() -> None:
    global _TELEMETRY_TOTAL_CACHE
    _SUMMARY_CACHE.clear()
    _TELEMETRY_TOTAL_CACHE = None


@app.get("/api/v1/iot/summary")
async def get_summary(
    request: Request, session: AsyncSession = Depends(get_session)
) -> dict[str, int]:
    """设备与遥测计数按 ctx 租户作用域统计，插件/产品为全局目录计数。"""
    scope_tid = _resolve_iot_tenant_scope(request, None)
    now_mono = time.monotonic()
    cached = _SUMMARY_CACHE.get(scope_tid)
    if cached is not None and now_mono < cached[0]:
        return cached[1]

    dev_stmt = select(
        func.count(IoTDevice.id),
        func.count(IoTDevice.id).filter(IoTDevice.online_status == "ONLINE"),
        func.count(IoTDevice.id).filter(
            IoTDevice.online_status.in_(("OFFLINE", "GATEWAY_OFFLINE"))
        ),
        func.count(IoTDevice.id).filter(IoTDevice.alarm_active.is_(True)),
    )
    tele_stmt = select(func.count(IoTTelemetry.id))
    alarm_stmt = tele_stmt.where(IoTTelemetry.is_alarm.is_(True))
    if scope_tid:
        dev_stmt = dev_stmt.where(IoTDevice.tenant_id == scope_tid)
        # 遥测本身无租户列，经设备表限定本租户
        tele_stmt = tele_stmt.join(IoTDevice, IoTDevice.id == IoTTelemetry.device_id).where(
            IoTDevice.tenant_id == scope_tid
        )
        alarm_stmt = alarm_stmt.join(IoTDevice, IoTDevice.id == IoTTelemetry.device_id).where(
            IoTDevice.tenant_id == scope_tid
        )
    dev_row = (await session.execute(dev_stmt)).one()
    alarms = int((await session.execute(alarm_stmt)).scalar_one())
    tele = int((await session.execute(tele_stmt)).scalar_one())
    plugins = int((await session.execute(select(func.count(IoTPlugin.id)))).scalar_one())
    products = int((await session.execute(select(func.count(IoTProduct.id)))).scalar_one())
    result = {
        "total_devices": int(dev_row[0] or 0),
        "online_devices": int(dev_row[1] or 0),
        "offline_devices": int(dev_row[2] or 0),
        "alarm_devices": int(dev_row[3] or 0),
        "alarm_count": alarms,
        "telemetry_count": tele,
        "plugin_count": plugins,
        "product_count": products,
    }
    _SUMMARY_CACHE[scope_tid] = (now_mono + 3.0, result)
    return result


# ---------- Protocol Plugins ----------
def _is_iot_platform_admin(request: Request) -> bool:
    """平台超管或 SYSTEM 系统上下文才算全局运维面。

    无 ctx 时只有显式关闭鉴权的本地开发才放行；鉴权开启却无 ctx
    说明中间件被绕过，必须 fail-closed，不能再默认当平台超管。
    """
    ctx = getattr(request.state, "tenant_context", None)
    if ctx is None:
        return not service_auth_required()
    if getattr(ctx, "actor_type", None) == ActorType.SYSTEM:
        return True
    return str(getattr(ctx, "effective_tenant_path", "")).strip("/") == "platform"


def _require_iot_platform_admin(request: Request) -> None:
    """垂直越权防线：全局运维面（插件包/物模型/测试发布/清扫）仅平台超管。"""
    if not _is_iot_platform_admin(request):
        raise HTTPException(status_code=403, detail="仅平台超级管理员可执行该 IoT 全局运维操作")


def _resolve_iot_tenant_scope(request: Request, explicit_tenant_id: str | None) -> str | None:
    """水平越权防线：租户作用域只认已验证 ctx，绝不信任 X-Tenant-Id。

    非平台调用方的作用域恒为 ctx 的 effective_tenant_id，请求声称的
    tenant_id 与请求头一律忽略；平台超管/SYSTEM/机器接入密钥可指定
    任意租户（不指定即全平台）；无 ctx 且鉴权开启直接 401，
    显式关闭鉴权的本地开发才回退请求声称值（存量测试口径）。
    """
    ctx = getattr(request.state, "tenant_context", None)
    if ctx is None:
        if getattr(request.state, "ingest_key_authenticated", False):
            return explicit_tenant_id
        if service_auth_required():
            raise HTTPException(status_code=401, detail="缺少已验证的租户上下文，拒绝执行。")
        return explicit_tenant_id or request.headers.get("X-Tenant-Id") or None
    if _is_iot_platform_admin(request):
        return explicit_tenant_id
    return ctx.effective_tenant_id


def _bind_iot_tenant(request: Request, claimed_tenant_id: str | None) -> str | None:
    """创建租户归属资源时绑定租户：非平台声称他租户一律 403 并以 ctx 覆盖。"""
    if _is_iot_platform_admin(request):
        # 平台超管/SYSTEM 可为任意租户创建；无 ctx 的本地开发同理回退声称值
        if getattr(request.state, "tenant_context", None) is None:
            return claimed_tenant_id or request.headers.get("X-Tenant-Id") or None
        return claimed_tenant_id
    ctx = enforce_ctx_identity(request, tenant_id=claimed_tenant_id)
    assert ctx is not None  # 鉴权开启无 ctx 已在 enforce 内 401
    return ctx.effective_tenant_id


@app.get("/api/v1/iot/plugins/sample-package")
async def download_sample_plugin() -> Response:
    data = build_sample_plugin_zip()
    return Response(
        content=data,
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="demo-modbus-sim-1.0.0.zip"'},
    )


@app.get("/api/v1/iot/plugins", response_model=PageOut[PluginOut])
async def list_plugins(
    request: Request,
    page: int | None = Query(default=None, ge=1),
    page_size: int | None = Query(default=None, ge=1, le=100),
    limit: int | None = Query(default=None, ge=1, le=100),
    offset: int | None = Query(default=None, ge=0),
    session: AsyncSession = Depends(get_session),
) -> PageOut[PluginOut]:
    _require_iot_platform_admin(request)
    current, size, start = _resolve_page(page, page_size, limit, offset)
    total = int((await session.execute(select(func.count(IoTPlugin.id)))).scalar_one())
    rows = list(
        (
            await session.execute(
                select(IoTPlugin)
                .order_by(desc(IoTPlugin.created_at), desc(IoTPlugin.id))
                .limit(size)
                .offset(start)
            )
        )
        .scalars()
        .all()
    )
    return PageOut(items=[_plugin_out(p) for p in rows], total=total, page=current, page_size=size)


@app.post("/api/v1/iot/plugins/upload", response_model=PluginOut, status_code=status.HTTP_201_CREATED)
async def upload_plugin(
    request: Request,
    session: AsyncSession = Depends(get_session),
) -> PluginOut:
    _require_iot_platform_admin(request)
    ct = request.headers.get("content-type", "")
    if "multipart/form-data" not in ct.lower():
        raise HTTPException(status_code=400, detail="请使用 multipart/form-data 上传 .zip 插件包")
    fields, part = _parse_multipart_form(ct, await request.body())
    if part is None:
        raise HTTPException(status_code=400, detail="请上传插件包")
    missing = [
        label
        for key, label in (("name", "名称"), ("version", "版本"), ("protocol", "协议类型"))
        if not fields.get(key)
    ]
    if missing:
        raise HTTPException(status_code=422, detail=f"请填写{'、'.join(missing)}")
    _, zip_bytes = part
    try:
        meta = validate_and_save_plugin_zip(zip_bytes)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    meta["name"] = fields["name"]
    meta["version"] = fields["version"]
    meta["protocol"] = fields["protocol"].upper()
    if fields.get("plugin_code"):
        meta["plugin_code"] = fields["plugin_code"]
    if fields.get("description"):
        meta["description"] = fields["description"]
    meta["presence_policy"] = default_presence_policy(meta["protocol"])

    existing = (
        await session.execute(select(IoTPlugin).where(IoTPlugin.plugin_code == meta["plugin_code"]))
    ).scalar_one_or_none()
    if existing is not None:
        existing.name = meta["name"]
        existing.version = meta["version"]
        existing.protocol = meta["protocol"]
        existing.entry_point = meta["entry_point"]
        existing.description = meta["description"]
        existing.manifest_json = meta["manifest_json"]
        existing.config_schema = meta["config_schema"]
        existing.presence_policy = meta.get("presence_policy") or default_presence_policy(meta["protocol"])
        existing.package_path = meta["package_path"]
        existing.sha256 = meta["sha256"]
        existing.status = "ENABLED"
        existing.error_msg = None
        plugin = existing
    else:
        plugin = IoTPlugin(**meta, status="ENABLED")
        session.add(plugin)
    await session.commit()
    await session.refresh(plugin)
    return _plugin_out(plugin)


@app.post("/api/v1/iot/plugins/{plugin_id}/toggle", response_model=PluginOut)
async def toggle_plugin(
    plugin_id: str,
    request: Request,
    session: AsyncSession = Depends(get_session),
) -> PluginOut:
    _require_iot_platform_admin(request)
    p = await session.get(IoTPlugin, plugin_id)
    if p is None:
        raise HTTPException(status_code=404, detail="插件不存在")
    p.status = "DISABLED" if p.status == "ENABLED" else "ENABLED"
    await session.commit()
    await session.refresh(p)
    return _plugin_out(p)


@app.delete("/api/v1/iot/plugins/{plugin_id}")
async def delete_plugin(
    plugin_id: str,
    request: Request,
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    _require_iot_platform_admin(request)
    p = await session.get(IoTPlugin, plugin_id)
    if p is None:
        raise HTTPException(status_code=404, detail="插件不存在")
    await session.delete(p)
    await session.commit()
    return {"deleted": True, "id": plugin_id}


# ---------- Plugin Instances ----------
@app.get("/api/v1/iot/plugin-instances", response_model=PageOut[PluginInstanceOut])
async def list_plugin_instances(
    request: Request,
    page: int | None = Query(default=None, ge=1),
    page_size: int | None = Query(default=None, ge=1, le=100),
    limit: int | None = Query(default=None, ge=1, le=100),
    offset: int | None = Query(default=None, ge=0),
    session: AsyncSession = Depends(get_session),
) -> PageOut[PluginInstanceOut]:
    scope_tid = _resolve_iot_tenant_scope(request, None)
    current, size, start = _resolve_page(page, page_size, limit, offset)
    count_stmt = select(func.count(IoTPluginInstance.id))
    list_stmt = select(IoTPluginInstance).order_by(
        desc(IoTPluginInstance.created_at), desc(IoTPluginInstance.id)
    )
    if scope_tid:
        count_stmt = count_stmt.where(IoTPluginInstance.tenant_id == scope_tid)
        list_stmt = list_stmt.where(IoTPluginInstance.tenant_id == scope_tid)
    total = int((await session.execute(count_stmt)).scalar_one())
    rows = list((await session.execute(list_stmt.limit(size).offset(start))).scalars().all())
    plugin_ids = {i.plugin_id for i in rows}
    pmap: dict[str, str] = {}
    if plugin_ids:
        pmap = {
            pid: name
            for pid, name in (
                await session.execute(
                    select(IoTPlugin.id, IoTPlugin.name).where(IoTPlugin.id.in_(plugin_ids))
                )
            ).all()
        }
    return PageOut(
        items=[
            PluginInstanceOut(
                id=i.id,
                plugin_id=i.plugin_id,
                plugin_name=pmap.get(i.plugin_id),
                tenant_id=i.tenant_id,
                name=i.name,
                config_json=i.config_json or {},
                status=i.status,
                created_at=i.created_at,
            )
            for i in rows
        ],
        total=total,
        page=current,
        page_size=size,
    )


@app.post(
    "/api/v1/iot/plugin-instances", response_model=PluginInstanceOut, status_code=status.HTTP_201_CREATED
)
async def create_plugin_instance(
    payload: PluginInstanceCreate,
    request: Request,
    session: AsyncSession = Depends(get_session),
) -> PluginInstanceOut:
    tenant_id = _bind_iot_tenant(request, payload.tenant_id)
    plugin = await session.get(IoTPlugin, payload.plugin_id)
    if plugin is None:
        raise HTTPException(status_code=404, detail="关联插件不存在")
    inst = IoTPluginInstance(
        plugin_id=plugin.id,
        tenant_id=tenant_id,
        name=payload.name.strip(),
        config_json=payload.config_json,
        status="RUNNING",
    )
    session.add(inst)
    await session.commit()
    await session.refresh(inst)
    return PluginInstanceOut(
        id=inst.id,
        plugin_id=inst.plugin_id,
        plugin_name=plugin.name,
        tenant_id=inst.tenant_id,
        name=inst.name,
        config_json=inst.config_json or {},
        status=inst.status,
        created_at=inst.created_at,
    )


# ---------- Products & TSL (物模型) ----------
def _product_out(row: IoTProduct, plugin_name: str | None) -> ProductOut:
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


@app.get("/api/v1/iot/products", response_model=PageOut[ProductOut])
async def list_products(
    page: int | None = Query(default=None, ge=1),
    page_size: int | None = Query(default=None, ge=1, le=100),
    limit: int | None = Query(default=None, ge=1, le=100),
    offset: int | None = Query(default=None, ge=0),
    session: AsyncSession = Depends(get_session),
) -> PageOut[ProductOut]:
    current, size, start = _resolve_page(page, page_size, limit, offset)
    total = int((await session.execute(select(func.count(IoTProduct.id)))).scalar_one())
    rows = list(
        (
            await session.execute(
                select(IoTProduct)
                .order_by(desc(IoTProduct.created_at), desc(IoTProduct.id))
                .limit(size)
                .offset(start)
            )
        )
        .scalars()
        .all()
    )
    plugin_ids = {r.plugin_id for r in rows if r.plugin_id}
    pmap: dict[str, str] = {}
    if plugin_ids:
        pmap = {
            pid: name
            for pid, name in (
                await session.execute(
                    select(IoTPlugin.id, IoTPlugin.name).where(IoTPlugin.id.in_(plugin_ids))
                )
            ).all()
        }
    return PageOut(
        items=[_product_out(r, pmap.get(r.plugin_id) if r.plugin_id else None) for r in rows],
        total=total,
        page=current,
        page_size=size,
    )


@app.post("/api/v1/iot/products", response_model=ProductOut, status_code=status.HTTP_201_CREATED)
async def create_product(
    payload: ProductCreate,
    request: Request,
    session: AsyncSession = Depends(get_session),
) -> ProductOut:
    _require_iot_platform_admin(request)
    dup = (
        await session.execute(select(IoTProduct).where(IoTProduct.product_code == payload.product_code))
    ).scalar_one_or_none()
    if dup is not None:
        raise HTTPException(status_code=409, detail=f"产品编码「{payload.product_code}」已存在")
    prod = IoTProduct(
        product_code=payload.product_code.strip(),
        name=payload.name.strip(),
        category=payload.category.upper(),
        plugin_id=payload.plugin_id or None,
        presence_timeout_sec=payload.presence_timeout_sec,
        report_interval_sec=payload.report_interval_sec,
        tsl_schema=payload.tsl_schema,
    )
    session.add(prod)
    await session.commit()
    await session.refresh(prod)
    return _product_out(prod, None)


@app.put("/api/v1/iot/products/{product_id}", response_model=ProductOut)
async def update_product(
    product_id: str,
    payload: ProductUpdate,
    request: Request,
    session: AsyncSession = Depends(get_session),
) -> ProductOut:
    _require_iot_platform_admin(request)
    prod = await session.get(IoTProduct, product_id)
    if prod is None:
        raise HTTPException(status_code=404, detail="产品不存在")
    for field in (
        "name",
        "category",
        "plugin_id",
        "tsl_schema",
        "status",
        "presence_timeout_sec",
        "report_interval_sec",
    ):
        val = getattr(payload, field)
        if val is not None:
            setattr(prod, field, val)
    await session.commit()
    await session.refresh(prod)
    return _product_out(prod, None)


@app.delete("/api/v1/iot/products/{product_id}")
async def delete_product(
    product_id: str,
    request: Request,
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    _require_iot_platform_admin(request)
    prod = await session.get(IoTProduct, product_id)
    if prod is None:
        raise HTTPException(status_code=404, detail="产品不存在")
    await session.delete(prod)
    await session.commit()
    return {"deleted": True, "id": product_id}


# ---------- Devices & Telemetry ----------
def _device_filters(
    stmt: Any,
    *,
    tenant_id: str | None,
    keyword: str | None,
    status_filter: str | None,
    protocol: str | None,
) -> Any:
    if tenant_id:
        stmt = stmt.where(IoTDevice.tenant_id == tenant_id)
    if status_filter == "ALARM":
        stmt = stmt.where(IoTDevice.alarm_active.is_(True))
    elif status_filter == "OFFLINE":
        stmt = stmt.where(IoTDevice.online_status.in_(("OFFLINE", "GATEWAY_OFFLINE")))
    elif status_filter:
        stmt = stmt.where(IoTDevice.online_status == status_filter)
    if protocol:
        stmt = stmt.where(IoTDevice.protocol == protocol)
    if keyword and keyword.strip():
        pat = f"%{keyword.strip()}%"
        stmt = stmt.where(
            IoTDevice.device_code.ilike(pat) | IoTDevice.name.ilike(pat) | IoTDevice.location.ilike(pat)
        )
    return stmt


@app.get("/api/v1/iot/devices", response_model=PageOut[DeviceListItem])
async def list_devices(
    request: Request,
    tenant_id: str | None = Query(default=None),
    keyword: str | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    protocol: str | None = Query(default=None),
    page: int | None = Query(default=None, ge=1),
    page_size: int | None = Query(default=None, ge=1, le=100),
    limit: int | None = Query(default=None, ge=1, le=100),
    offset: int | None = Query(default=None, ge=0),
    session: AsyncSession = Depends(get_session),
) -> PageOut[DeviceListItem]:
    effective_tid = _resolve_iot_tenant_scope(request, tenant_id)
    current, size, start = _resolve_page(page, page_size, limit, offset)
    filters = {
        "tenant_id": effective_tid,
        "keyword": keyword,
        "status_filter": status_filter,
        "protocol": protocol,
    }
    total = int(
        (await session.execute(_device_filters(select(func.count(IoTDevice.id)), **filters))).scalar_one()
    )
    stmt = _device_filters(
        select(IoTDevice).order_by(desc(IoTDevice.created_at), desc(IoTDevice.id)),
        **filters,
    )
    rows = list((await session.execute(stmt.limit(size).offset(start))).scalars().all())
    return PageOut(items=[_dev_list_item(d) for d in rows], total=total, page=current, page_size=size)


@app.get("/api/v1/iot/devices/{device_id}", response_model=DeviceDetailOut)
async def get_device(
    device_id: str,
    request: Request,
    session: AsyncSession = Depends(get_session),
) -> DeviceDetailOut:
    dev = await _load_scoped_device(device_id, request, session)
    product_name = None
    tsl_schema: dict[str, Any] | None = None
    if dev.product_id:
        product = await session.get(IoTProduct, dev.product_id)
        if product is not None:
            product_name = product.name
            tsl_schema = product.tsl_schema or {}
    base = _dev_out(dev)
    return DeviceDetailOut(
        **base.model_dump(),
        product_name=product_name,
        shadow_items=_translate_shadow_items(dev.shadow_reported, tsl_schema),
        events=_tsl_events(tsl_schema),
        services=_tsl_services(tsl_schema),
    )


@app.post("/api/v1/iot/devices/{device_id}/services/invoke", response_model=ServiceCallOut)
async def invoke_device_service(
    device_id: str,
    payload: ServiceInvokeIn,
    request: Request,
    session: AsyncSession = Depends(get_session),
) -> ServiceCallOut:
    dev = await _load_scoped_device(device_id, request, session)
    product = await session.get(IoTProduct, dev.product_id) if dev.product_id else None
    services = _tsl_services(product.tsl_schema if product else None)
    service = next((item for item in services if str(item.get("code")) == payload.service_code), None)
    if service is None:
        raise HTTPException(status_code=404, detail=f"物模型未定义服务: {payload.service_code}")
    missing = [
        str(param.get("name") or param.get("code"))
        for param in service.get("input_params") or []
        if isinstance(param, dict)
        and param.get("code")
        and param.get("required") is True
        and payload.params.get(str(param.get("code"))) in (None, "")
    ]
    if missing:
        raise HTTPException(status_code=422, detail=f"缺少必填参数: {', '.join(missing)}")

    plugin_code, package_path, entry_point = await _resolve_product_plugin(session, product)
    try:
        protocol_payload = encode_protocol_command(
            package_path, entry_point, payload.service_code, payload.params
        )
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"协议编码失败: {exc}") from exc
    protocol_payload.setdefault("device_code", dev.device_code)
    result: dict[str, Any] = {"protocol_payload": protocol_payload, "plugin_code": plugin_code}
    for out in service.get("output_params") or []:
        if isinstance(out, dict) and out.get("code") == "ok":
            result["ok"] = True
    status_text = "ACCEPTED"
    if os.getenv("MQTT_ENABLED", "false").lower() == "true":
        topic = f"tian/{dev.device_code}/command"
        try:
            await asyncio.to_thread(
                publish_mqtt_sync,
                os.getenv("MQTT_HOST", "mosquitto"),
                int(os.getenv("MQTT_PORT", "1883")),
                topic,
                protocol_payload,
            )
            status_text = "SENT"
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"服务指令下发失败: {exc}") from exc

    row = IoTServiceCall(
        device_id=dev.id,
        service_code=payload.service_code,
        service_name=str(service.get("name") or payload.service_code),
        call_type=str(service.get("call_type") or "async"),
        params_json=payload.params,
        result_json=result,
        status=status_text,
    )
    session.add(row)
    await session.commit()
    await session.refresh(row)
    return _service_call_out(row)


@app.get("/api/v1/iot/devices/{device_id}/service-calls", response_model=PageOut[ServiceCallOut])
async def list_device_service_calls(
    device_id: str,
    request: Request,
    page: int | None = Query(default=None, ge=1),
    page_size: int | None = Query(default=None, ge=1, le=100),
    session: AsyncSession = Depends(get_session),
) -> PageOut[ServiceCallOut]:
    await _load_scoped_device(device_id, request, session)
    current, size, start = _resolve_page(page, page_size, None, None)
    total = int(
        (
            await session.execute(
                select(func.count(IoTServiceCall.id)).where(IoTServiceCall.device_id == device_id)
            )
        ).scalar_one()
    )
    rows = list(
        (
            await session.execute(
                select(IoTServiceCall)
                .where(IoTServiceCall.device_id == device_id)
                .order_by(desc(IoTServiceCall.created_at), desc(IoTServiceCall.id))
                .limit(size)
                .offset(start)
            )
        )
        .scalars()
        .all()
    )
    return PageOut(items=[_service_call_out(row) for row in rows], total=total, page=current, page_size=size)


@app.get("/api/v1/iot/devices/{device_id}/events", response_model=PageOut[DeviceEventOut])
async def list_device_events(
    device_id: str,
    request: Request,
    page: int | None = Query(default=None, ge=1),
    page_size: int | None = Query(default=None, ge=1, le=100),
    session: AsyncSession = Depends(get_session),
) -> PageOut[DeviceEventOut]:
    dev = await _load_scoped_device(device_id, request, session)
    product = await session.get(IoTProduct, dev.product_id) if dev.product_id else None
    event_specs = {
        str(item.get("code")): item.get("output_params") or []
        for item in _tsl_events(product.tsl_schema if product else None)
    }
    current, size, start = _resolve_page(page, page_size, None, None)
    total = int(
        (
            await session.execute(
                select(func.count(IoTDeviceEvent.id)).where(IoTDeviceEvent.device_id == device_id)
            )
        ).scalar_one()
    )
    rows = list(
        (
            await session.execute(
                select(IoTDeviceEvent)
                .where(IoTDeviceEvent.device_id == device_id)
                .order_by(desc(IoTDeviceEvent.recorded_at), desc(IoTDeviceEvent.id))
                .limit(size)
                .offset(start)
            )
        )
        .scalars()
        .all()
    )
    return PageOut(
        items=[
            _event_out(
                row,
                event_specs.get(row.event_code) if isinstance(event_specs.get(row.event_code), list) else [],
            )
            for row in rows
        ],
        total=total,
        page=current,
        page_size=size,
    )


@app.post("/api/v1/iot/devices", response_model=DeviceOut, status_code=status.HTTP_201_CREATED)
async def create_device(
    payload: DeviceCreate,
    request: Request,
    session: AsyncSession = Depends(get_session),
) -> DeviceOut:
    tenant_id = _bind_iot_tenant(request, payload.tenant_id)
    if payload.plugin_instance_id:
        # 绑定的插件实例须与设备同租户（或平台级无租户实例）
        inst = await session.get(IoTPluginInstance, payload.plugin_instance_id)
        if inst is None or (inst.tenant_id and inst.tenant_id != tenant_id):
            raise HTTPException(status_code=404, detail="关联插件实例不存在")
    exists = (
        await session.execute(select(IoTDevice).where(IoTDevice.device_code == payload.device_code))
    ).scalar_one_or_none()
    if exists is not None:
        raise HTTPException(status_code=409, detail=f"设备编码「{payload.device_code}」已存在")
    dev = IoTDevice(
        tenant_id=tenant_id,
        product_id=payload.product_id or None,
        plugin_instance_id=payload.plugin_instance_id or None,
        device_code=payload.device_code.strip(),
        name=payload.name.strip(),
        category=payload.category.upper(),
        protocol=payload.protocol.upper(),
        location=payload.location,
        gateway_code=payload.gateway_code,
        status="OFFLINE",
        online_status="OFFLINE",
        alarm_active=False,
        last_seen_at=None,
        meta_json=payload.meta_json,
    )
    session.add(dev)
    await session.commit()
    await session.refresh(dev)
    return _dev_out(dev)


@app.put("/api/v1/iot/devices/{device_id}", response_model=DeviceOut)
async def update_device(
    device_id: str,
    payload: DeviceUpdate,
    request: Request,
    session: AsyncSession = Depends(get_session),
) -> DeviceOut:
    dev = await _load_scoped_device(device_id, request, session)
    for field in ("name", "category", "protocol", "location", "status", "is_enabled", "product_id"):
        val = getattr(payload, field)
        if val is not None:
            setattr(dev, field, val)
    await session.commit()
    await session.refresh(dev)
    return _dev_out(dev)


@app.delete("/api/v1/iot/devices/{device_id}")
async def delete_device(
    device_id: str,
    request: Request,
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    dev = await _load_scoped_device(device_id, request, session)
    await session.delete(dev)
    await session.commit()
    return {"deleted": True, "id": device_id}


@app.post(
    "/api/v1/iot/devices/{device_id}/telemetry",
    response_model=TelemetryOut,
    status_code=status.HTTP_201_CREATED,
)
async def report_telemetry(
    device_id: str,
    payload: TelemetryIn,
    request: Request,
    session: AsyncSession = Depends(get_session),
) -> TelemetryOut:
    dev = await _load_scoped_device(device_id, request, session)
    dev.online_status = "ONLINE"
    dev.alarm_active = payload.is_alarm
    dev.status = "ONLINE"
    dev.last_seen_at = datetime.now(UTC)
    shadow = dict(dev.shadow_reported or {})
    shadow[payload.metric_key.strip()] = payload.metric_value.strip()
    dev.shadow_reported = shadow
    rec = IoTTelemetry(
        device_id=dev.id,
        metric_key=payload.metric_key.strip(),
        metric_value=payload.metric_value.strip(),
        unit=payload.unit,
        is_alarm=payload.is_alarm,
        payload_json=payload.payload_json,
    )
    session.add(rec)
    await session.commit()
    await session.refresh(rec)
    return TelemetryOut(
        id=rec.id,
        device_id=rec.device_id,
        device_code=dev.device_code,
        device_name=dev.name,
        metric_key=rec.metric_key,
        metric_value=rec.metric_value,
        unit=rec.unit,
        is_alarm=rec.is_alarm,
        payload_json=rec.payload_json or {},
        recorded_at=rec.recorded_at,
    )


@app.get("/api/v1/iot/telemetry", response_model=PageOut[TelemetryOut])
async def list_telemetry(
    request: Request,
    tenant_id: str | None = Query(default=None),
    device_id: str | None = Query(default=None),
    keyword: str | None = Query(default=None),
    metric_key: str | None = Query(default=None),
    alarm_only: bool = Query(default=False),
    page: int | None = Query(default=None, ge=1),
    page_size: int | None = Query(default=None, ge=1, le=100),
    limit: int | None = Query(default=None, ge=1, le=100),
    offset: int | None = Query(default=None, ge=0),
    session: AsyncSession = Depends(get_session),
) -> PageOut[TelemetryOut]:
    global _TELEMETRY_TOTAL_CACHE
    effective_tid = _resolve_iot_tenant_scope(request, tenant_id)
    current, size, start = _resolve_page(page, page_size, limit, offset)
    kw = keyword.strip() if keyword and keyword.strip() else None
    mk = metric_key.strip() if metric_key and metric_key.strip() else None

    stmt = select(IoTTelemetry).order_by(desc(IoTTelemetry.recorded_at), desc(IoTTelemetry.id))
    count_stmt = select(func.count(IoTTelemetry.id))

    if effective_tid:
        stmt = stmt.join(IoTDevice, IoTDevice.id == IoTTelemetry.device_id).where(
            IoTDevice.tenant_id == effective_tid
        )
        count_stmt = count_stmt.join(IoTDevice, IoTDevice.id == IoTTelemetry.device_id).where(
            IoTDevice.tenant_id == effective_tid
        )

    # Resolve matching device IDs first via pg_trgm GIN index to avoid cross-table OR full scans
    if kw:
        pattern = f"%{kw}%"
        dev_match_stmt = select(IoTDevice.id).where(
            IoTDevice.device_code.ilike(pattern) | IoTDevice.name.ilike(pattern)
        )
        if effective_tid:
            dev_match_stmt = dev_match_stmt.where(IoTDevice.tenant_id == effective_tid)
        matched_dev_ids = list((await session.execute(dev_match_stmt.limit(500))).scalars().all())
        if matched_dev_ids:
            cond = IoTTelemetry.device_id.in_(matched_dev_ids) | IoTTelemetry.metric_key.ilike(pattern)
        else:
            cond = IoTTelemetry.metric_key.ilike(pattern)
        stmt = stmt.where(cond)
        count_stmt = count_stmt.where(cond)

    if mk:
        stmt = stmt.where(IoTTelemetry.metric_key == mk)
        count_stmt = count_stmt.where(IoTTelemetry.metric_key == mk)
    if device_id:
        stmt = stmt.where(IoTTelemetry.device_id == device_id)
        count_stmt = count_stmt.where(IoTTelemetry.device_id == device_id)
    if alarm_only:
        stmt = stmt.where(IoTTelemetry.is_alarm.is_(True))
        count_stmt = count_stmt.where(IoTTelemetry.is_alarm.is_(True))

    is_unfiltered = not (effective_tid or kw or mk or device_id or alarm_only)
    now_mono = time.monotonic()
    if is_unfiltered and _TELEMETRY_TOTAL_CACHE is not None and now_mono < _TELEMETRY_TOTAL_CACHE[0]:
        total = _TELEMETRY_TOTAL_CACHE[1]
    else:
        total = int((await session.execute(count_stmt)).scalar_one())
        if is_unfiltered:
            _TELEMETRY_TOTAL_CACHE = (now_mono + 5.0, total)
    rows = list((await session.execute(stmt.limit(size).offset(start))).scalars().all())
    row_dev_ids = {r.device_id for r in rows}
    devs: dict[str, tuple[str, str, str | None]] = {}
    prod_prop_labels: dict[str, dict[str, str]] = {}
    if row_dev_ids:
        dev_rows = (
            await session.execute(
                select(IoTDevice.id, IoTDevice.device_code, IoTDevice.name, IoTDevice.product_id).where(
                    IoTDevice.id.in_(row_dev_ids)
                )
            )
        ).all()
        devs = {did: (dcode, dname, pid) for did, dcode, dname, pid in dev_rows}
        prod_ids = {pid for _, _, pid in devs.values() if pid}
        if prod_ids:
            prod_rows = (
                await session.execute(
                    select(IoTProduct.id, IoTProduct.tsl_schema).where(IoTProduct.id.in_(prod_ids))
                )
            ).all()
            for pid, schema in prod_rows:
                labels: dict[str, str] = {}
                for prop in (schema or {}).get("properties") or []:
                    if isinstance(prop, dict) and prop.get("code") and prop.get("name"):
                        labels[str(prop["code"])] = str(prop["name"])
                prod_prop_labels[pid] = labels

    fallback_labels = {
        "temperature": "温度",
        "humidity": "湿度",
        "power_kw": "有功功率",
        "relay_on": "继电器状态",
        "firmware": "固件版本",
        "work_mode": "工作模式",
    }

    def _resolve_metric_label(dev_id: str, key: str) -> str:
        _, _, pid = devs.get(dev_id, ("", "", None))
        if pid and key in prod_prop_labels.get(pid, {}):
            return prod_prop_labels[pid][key]
        return fallback_labels.get(key, key)

    return PageOut(
        items=[
            TelemetryOut(
                id=r.id,
                device_id=r.device_id,
                device_code=devs.get(r.device_id, (None, None, None))[0],
                device_name=devs.get(r.device_id, (None, None, None))[1],
                metric_key=r.metric_key,
                metric_label=_resolve_metric_label(r.device_id, r.metric_key),
                metric_value=r.metric_value,
                unit=r.unit,
                is_alarm=r.is_alarm,
                payload_json=r.payload_json or {},
                recorded_at=r.recorded_at,
            )
            for r in rows
        ],
        total=total,
        page=current,
        page_size=size,
    )


@app.post("/api/v1/iot/plugins/{plugin_code}/ingest")
async def ingest_via_plugin(
    plugin_code: str,
    raw_payload: dict[str, Any],
    request: Request,
) -> dict[str, Any]:
    """插件解码接入：有界 LRU 元数据缓存 + 异步微批写入，租户作用域只认 ctx/机器密钥。"""
    await _meta_cache.ensure_catalog()
    plugin_meta = _meta_cache.plugins.get(plugin_code)
    if plugin_meta is None:
        _meta_cache.invalidate()
        await _meta_cache.ensure_catalog()
        plugin_meta = _meta_cache.plugins.get(plugin_code)
    if plugin_meta is None:
        raise HTTPException(status_code=404, detail=f"启用中的协议插件「{plugin_code}」不存在")

    pkg_path, entry_point = plugin_meta
    try:
        driver = load_plugin_driver(pkg_path, entry_point)
        decoded = driver.decode(raw_payload)
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"插件解码失败: {exc}") from exc

    records = decoded if isinstance(decoded, list) else [decoded]
    codes = {
        str(r.get("device_code", "")).strip() for r in records if isinstance(r, dict) and r.get("device_code")
    }
    if not codes:
        return {"plugin_code": plugin_code, "devices_processed": 0, "metrics_written": 0, "alarms": 0}

    dev_map = await _meta_cache.get_devices_batch(codes)
    # 登录用户只能写本租户设备；机器接入密钥/SYSTEM/平台为系统路径。
    # X-Tenant-Id 可任意伪造，绝不作为接入作用域依据。
    scoped_tenant_id = _resolve_iot_tenant_scope(request, None)

    now = datetime.now(UTC)
    devices_processed = 0
    metrics_written = 0
    alarms = 0
    rejected_cross_tenant = 0
    rows_to_insert: list[dict[str, Any]] = []
    event_rows: list[dict[str, Any]] = []
    shadow_updates: dict[str, tuple[dict[str, Any], str, datetime]] = {}

    for item in records:
        if not isinstance(item, dict):
            continue
        code = str(item.get("device_code", "")).strip()
        dev_info = dev_map.get(code)
        if dev_info is None:
            continue
        dev_id, dev_tenant_id, prod_id = dev_info
        # 跨租户写入拒绝：设备租户与已验证作用域不一致（含无租户设备被租户用户写）
        if scoped_tenant_id and dev_tenant_id != scoped_tenant_id:
            rejected_cross_tenant += 1
            continue
        props = item.get("properties") or {}
        if not isinstance(props, dict):
            continue
        tsl_schema = _meta_cache.products.get(prod_id) if prod_id else None
        any_alarm = False
        decoded_item = {
            "properties": props,
            "events": item.get("events") if isinstance(item.get("events"), list) else [],
        }
        for event in derive_tsl_events(tsl_schema, decoded_item):
            spec = event["spec"]
            event_rows.append(
                {
                    "device_id": dev_id,
                    "event_code": event["code"],
                    "event_name": str(spec.get("name") or event["code"]),
                    "level": str(spec.get("level") or "WARN"),
                    "params_json": event.get("params") or {},
                    "recorded_at": now,
                }
            )
            if str(spec.get("level") or "").upper() in {"WARN", "ERROR"}:
                any_alarm = True
                alarms += 1
        for k, v in props.items():
            alarm, unit = _eval_tsl_alarm_from_schema(tsl_schema, str(k), v)
            if alarm:
                any_alarm = True
                alarms += 1
            rows_to_insert.append(
                {
                    "device_id": dev_id,
                    "metric_key": str(k),
                    "metric_value": str(v),
                    "unit": unit,
                    "is_alarm": alarm,
                    "payload_json": {"plugin": plugin_code, "tenant_id": dev_tenant_id},
                    "recorded_at": now,
                }
            )
            metrics_written += 1
        shadow_updates[dev_id] = (props, "ALARM" if any_alarm else "ONLINE", now)
        devices_processed += 1

    if rows_to_insert or shadow_updates or event_rows:
        _batch_writer.enqueue(rows_to_insert, shadow_updates, event_rows)

    return {
        "plugin_code": plugin_code,
        "devices_processed": devices_processed,
        "metrics_written": metrics_written,
        "alarms": alarms,
        "rejected_cross_tenant": rejected_cross_tenant,
    }
