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
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import desc, func, insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from iot_service.models import (
    IoTBase,
    IoTDevice,
    IoTPlugin,
    IoTPluginInstance,
    IoTProduct,
    IoTTelemetry,
)
from iot_service.mqtt_worker import MQTTTelemetryWorker, publish_mqtt_sync
from iot_service.plugin_runtime import (
    build_sample_plugin_zip,
    load_plugin_driver,
    validate_and_save_plugin_zip,
)

_mqtt_worker: MQTTTelemetryWorker | None = None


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
                    await sess.execute(select(IoTPlugin).where(IoTPlugin.status == "ENABLED"))
                ).scalars().all()
                pr_rows = (await sess.execute(select(IoTProduct))).scalars().all()
            self.plugins = {
                p.plugin_code: (p.package_path, p.entry_point) for p in p_rows if p.package_path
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
        self._rows: list[dict[str, Any]] = []
        self._shadows: dict[str, tuple[dict[str, Any], str, datetime]] = {}
        self._task: asyncio.Task[None] | None = None
        self._stop = asyncio.Event()
        self.flushed_rows = 0

    def enqueue(
        self,
        telemetry_rows: list[dict[str, Any]],
        shadow_updates: dict[str, tuple[dict[str, Any], str, datetime]],
    ) -> None:
        self._rows.extend(telemetry_rows)
        for dev_id, (props, st, ts) in shadow_updates.items():
            prev = self._shadows.get(dev_id)
            if prev is None:
                self._shadows[dev_id] = (dict(props), st, ts)
            else:
                merged = prev[0]
                merged.update(props)
                self._shadows[dev_id] = (merged, "ALARM" if st == "ALARM" else prev[1], ts)

    async def flush_once(self) -> int:
        if not self._rows and not self._shadows:
            return 0
        rows_batch = self._rows
        self._rows = []
        shadows_batch = self._shadows
        self._shadows = {}

        async with SessionLocal() as sess:
            if rows_batch:
                # Chunk bulk Core INSERT to stay comfortably under asyncpg parameter limits
                for i in range(0, len(rows_batch), 1000):
                    await sess.execute(insert(IoTTelemetry), rows_batch[i : i + 1000])
            if shadows_batch:
                for dev_id in sorted(shadows_batch.keys()):
                    props, st, ts = shadows_batch[dev_id]
                    await sess.execute(
                        update(IoTDevice)
                        .where(IoTDevice.id == dev_id)
                        .values(shadow_reported=props, status=st, last_seen_at=ts)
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
    async with SessionLocal() as session:
        dev = (
            await session.execute(select(IoTDevice).where(IoTDevice.device_code == device_code))
        ).scalar_one_or_none()
        if dev is None:
            return
        prod = await session.get(IoTProduct, dev.product_id) if dev.product_id else None
        shadow = dict(dev.shadow_reported or {})
        any_alarm = False
        for k, v in payload.items():
            if k in ("ts", "timestamp", "sn", "device_code"):
                continue
            alarm, unit = _eval_tsl_alarm(prod, k, v)
            any_alarm = any_alarm or alarm
            shadow[k] = v
            session.add(
                IoTTelemetry(
                    device_id=dev.id,
                    metric_key=str(k),
                    metric_value=str(v),
                    unit=unit,
                    is_alarm=alarm,
                    payload_json={"source": "mqtt", "topic": topic, **payload},
                )
            )
        dev.shadow_reported = shadow
        dev.status = "ALARM" if any_alarm else "ONLINE"
        dev.last_seen_at = datetime.now(UTC)
        await session.commit()


DATABASE_URL = os.getenv(
    "IOT_DATABASE_URL",
    "postgresql+asyncpg://ehs:ehs_dev_password@postgres:5432/tian_iot_db",
)

engine = create_async_engine(
    DATABASE_URL,
    pool_pre_ping=True,
    pool_size=25,
    max_overflow=35,
    pool_timeout=30,
)
SessionLocal = async_sessionmaker(engine, expire_on_commit=False)


async def get_session() -> AsyncIterator[AsyncSession]:
    async with SessionLocal() as session:
        yield session


def _parse_multipart_file(content_type_header: str, body: bytes) -> tuple[str, bytes] | None:
    raw = f"Content-Type: {content_type_header}\r\nMIME-Version: 1.0\r\n\r\n".encode("latin-1") + body
    msg = BytesParser(policy=email_policy.default).parsebytes(raw)
    if msg.is_multipart():
        for part in msg.iter_parts():
            name = part.get_param("name", header="content-disposition")
            filename = part.get_filename()
            if name == "file" and filename is not None:
                return filename, part.get_payload(decode=True) or b""
    return None


class PluginOut(BaseModel):
    id: str
    plugin_code: str
    name: str
    version: str
    protocol: str
    entry_point: str
    description: str | None
    config_schema: dict[str, Any]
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
    tsl_schema: dict[str, Any] = Field(
        default_factory=lambda: {"properties": [], "events": [], "services": []}
    )


class ProductUpdate(BaseModel):
    name: str | None = None
    category: str | None = None
    plugin_id: str | None = None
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
    meta_json: dict[str, Any] = Field(default_factory=dict)


class DeviceUpdate(BaseModel):
    name: str | None = None
    category: str | None = None
    protocol: str | None = None
    location: str | None = None
    status: str | None = None
    is_enabled: bool | None = None
    product_id: str | None = None


class DeviceOut(BaseModel):
    id: str
    tenant_id: str | None
    product_id: str | None
    plugin_instance_id: str | None
    device_code: str
    name: str
    category: str
    protocol: str
    location: str | None
    status: str
    is_enabled: bool
    shadow_reported: dict[str, Any]
    last_seen_at: datetime | None
    meta_json: dict[str, Any]
    created_at: datetime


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
        sha256=p.sha256,
        status=p.status,
        error_msg=p.error_msg,
        created_at=p.created_at,
    )


def _dev_out(d: IoTDevice) -> DeviceOut:
    return DeviceOut(
        id=d.id,
        tenant_id=d.tenant_id,
        product_id=d.product_id,
        plugin_instance_id=d.plugin_instance_id,
        device_code=d.device_code,
        name=d.name,
        category=d.category,
        protocol=d.protocol,
        location=d.location,
        status=d.status,
        is_enabled=d.is_enabled,
        shadow_reported=d.shadow_reported or {},
        last_seen_at=d.last_seen_at,
        meta_json=d.meta_json or {},
        created_at=d.created_at,
    )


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


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    global _mqtt_worker
    async with engine.begin() as conn:
        await conn.run_sync(IoTBase.metadata.create_all)
    await _seed_demo_data()
    _batch_writer.start()
    if os.getenv("MQTT_ENABLED", "false").lower() == "true":
        _mqtt_worker = MQTTTelemetryWorker(
            host=os.getenv("MQTT_HOST", "mosquitto"),
            port=int(os.getenv("MQTT_PORT", "1883")),
            topic=os.getenv("MQTT_TOPIC", "tian/+/telemetry"),
            on_message=_handle_mqtt_message,
        )
        _mqtt_worker.start()
    try:
        yield
    finally:
        if _mqtt_worker is not None:
            await _mqtt_worker.stop()
            _mqtt_worker = None
        await _batch_writer.stop()
        await engine.dispose()


app = FastAPI(title="Tian-Admin IoT Microservice", version="0.3.0", lifespan=lifespan)


@app.get("/healthz")
async def healthz() -> dict[str, Any]:
    return {
        "status": "ok",
        "service": "iot-service",
        "database": "tian_iot_db",
        "mqtt_connected": bool(_mqtt_worker and _mqtt_worker.connected),
    }


class MqttTestPayload(BaseModel):
    device_code: str = Field(default="IOT-TEMP-001")
    payload: dict[str, Any] = Field(default_factory=lambda: {"temperature": 43.2, "humidity": 68})


@app.post("/api/v1/iot/mqtt/test-publish")
async def mqtt_test_publish(body: MqttTestPayload) -> dict[str, Any]:
    import asyncio

    host = os.getenv("MQTT_HOST", "mosquitto")
    port = int(os.getenv("MQTT_PORT", "1883"))
    topic = f"tian/{body.device_code}/telemetry"
    await asyncio.to_thread(publish_mqtt_sync, host, port, topic, body.payload)
    return {"published": True, "broker": f"{host}:{port}", "topic": topic, "payload": body.payload}


@app.get("/api/v1/iot/summary")
async def get_summary(session: AsyncSession = Depends(get_session)) -> dict[str, int]:
    total = int((await session.execute(select(func.count(IoTDevice.id)))).scalar_one())
    online = int(
        (
            await session.execute(select(func.count(IoTDevice.id)).where(IoTDevice.status == "ONLINE"))
        ).scalar_one()
    )
    alarms = int(
        (
            await session.execute(select(func.count(IoTTelemetry.id)).where(IoTTelemetry.is_alarm.is_(True)))
        ).scalar_one()
    )
    tele = int((await session.execute(select(func.count(IoTTelemetry.id)))).scalar_one())
    plugins = int((await session.execute(select(func.count(IoTPlugin.id)))).scalar_one())
    products = int((await session.execute(select(func.count(IoTProduct.id)))).scalar_one())
    return {
        "total_devices": total,
        "online_devices": online,
        "offline_devices": max(0, total - online),
        "alarm_count": alarms,
        "telemetry_count": tele,
        "plugin_count": plugins,
        "product_count": products,
    }


# ---------- Protocol Plugins ----------
@app.get("/api/v1/iot/plugins/sample-package")
async def download_sample_plugin() -> Response:
    data = build_sample_plugin_zip()
    return Response(
        content=data,
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="demo-modbus-sim-1.0.0.zip"'},
    )


@app.get("/api/v1/iot/plugins", response_model=list[PluginOut])
async def list_plugins(session: AsyncSession = Depends(get_session)) -> list[PluginOut]:
    rows = list(
        (await session.execute(select(IoTPlugin).order_by(desc(IoTPlugin.created_at)))).scalars().all()
    )
    return [_plugin_out(p) for p in rows]


@app.post("/api/v1/iot/plugins/upload", response_model=PluginOut, status_code=status.HTTP_201_CREATED)
async def upload_plugin(
    request: Request,
    session: AsyncSession = Depends(get_session),
) -> PluginOut:
    ct = request.headers.get("content-type", "")
    if "multipart/form-data" not in ct.lower():
        raise HTTPException(status_code=400, detail="请使用 multipart/form-data 上传 .zip 插件包")
    part = _parse_multipart_file(ct, await request.body())
    if part is None:
        raise HTTPException(status_code=400, detail="未检测到 file 字段")
    _, zip_bytes = part
    try:
        meta = validate_and_save_plugin_zip(zip_bytes)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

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
    session: AsyncSession = Depends(get_session),
) -> PluginOut:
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
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    p = await session.get(IoTPlugin, plugin_id)
    if p is None:
        raise HTTPException(status_code=404, detail="插件不存在")
    await session.delete(p)
    await session.commit()
    return {"deleted": True, "id": plugin_id}


# ---------- Plugin Instances ----------
@app.get("/api/v1/iot/plugin-instances", response_model=list[PluginInstanceOut])
async def list_plugin_instances(session: AsyncSession = Depends(get_session)) -> list[PluginInstanceOut]:
    rows = list(
        (await session.execute(select(IoTPluginInstance).order_by(desc(IoTPluginInstance.created_at))))
        .scalars()
        .all()
    )
    pmap = {p.id: p.name for p in (await session.execute(select(IoTPlugin))).scalars().all()}
    return [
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
    ]


@app.post(
    "/api/v1/iot/plugin-instances", response_model=PluginInstanceOut, status_code=status.HTTP_201_CREATED
)
async def create_plugin_instance(
    payload: PluginInstanceCreate,
    session: AsyncSession = Depends(get_session),
) -> PluginInstanceOut:
    plugin = await session.get(IoTPlugin, payload.plugin_id)
    if plugin is None:
        raise HTTPException(status_code=404, detail="关联插件不存在")
    inst = IoTPluginInstance(
        plugin_id=plugin.id,
        tenant_id=payload.tenant_id,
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
@app.get("/api/v1/iot/products", response_model=list[ProductOut])
async def list_products(session: AsyncSession = Depends(get_session)) -> list[ProductOut]:
    rows = list(
        (await session.execute(select(IoTProduct).order_by(desc(IoTProduct.created_at)))).scalars().all()
    )
    pmap = {p.id: p.name for p in (await session.execute(select(IoTPlugin))).scalars().all()}
    return [
        ProductOut(
            id=r.id,
            product_code=r.product_code,
            name=r.name,
            category=r.category,
            plugin_id=r.plugin_id,
            plugin_name=pmap.get(r.plugin_id) if r.plugin_id else None,
            tsl_schema=r.tsl_schema or {"properties": [], "events": [], "services": []},
            status=r.status,
            created_at=r.created_at,
        )
        for r in rows
    ]


@app.post("/api/v1/iot/products", response_model=ProductOut, status_code=status.HTTP_201_CREATED)
async def create_product(
    payload: ProductCreate,
    session: AsyncSession = Depends(get_session),
) -> ProductOut:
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
        tsl_schema=payload.tsl_schema,
    )
    session.add(prod)
    await session.commit()
    await session.refresh(prod)
    return ProductOut(
        id=prod.id,
        product_code=prod.product_code,
        name=prod.name,
        category=prod.category,
        plugin_id=prod.plugin_id,
        tsl_schema=prod.tsl_schema or {},
        status=prod.status,
        created_at=prod.created_at,
    )


@app.put("/api/v1/iot/products/{product_id}", response_model=ProductOut)
async def update_product(
    product_id: str,
    payload: ProductUpdate,
    session: AsyncSession = Depends(get_session),
) -> ProductOut:
    prod = await session.get(IoTProduct, product_id)
    if prod is None:
        raise HTTPException(status_code=404, detail="产品不存在")
    for field in ("name", "category", "plugin_id", "tsl_schema", "status"):
        val = getattr(payload, field)
        if val is not None:
            setattr(prod, field, val)
    await session.commit()
    await session.refresh(prod)
    return ProductOut(
        id=prod.id,
        product_code=prod.product_code,
        name=prod.name,
        category=prod.category,
        plugin_id=prod.plugin_id,
        tsl_schema=prod.tsl_schema or {},
        status=prod.status,
        created_at=prod.created_at,
    )


@app.delete("/api/v1/iot/products/{product_id}")
async def delete_product(
    product_id: str,
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    prod = await session.get(IoTProduct, product_id)
    if prod is None:
        raise HTTPException(status_code=404, detail="产品不存在")
    await session.delete(prod)
    await session.commit()
    return {"deleted": True, "id": product_id}


# ---------- Devices & Telemetry ----------
@app.get("/api/v1/iot/devices", response_model=list[DeviceOut])
async def list_devices(
    request: Request,
    tenant_id: str | None = Query(default=None),
    keyword: str | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    protocol: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_session),
) -> list[DeviceOut]:
    effective_tid = tenant_id or request.headers.get("X-Tenant-Id") or None
    stmt = select(IoTDevice).order_by(desc(IoTDevice.created_at))
    if effective_tid:
        stmt = stmt.where(IoTDevice.tenant_id == effective_tid)
    if status_filter:
        stmt = stmt.where(IoTDevice.status == status_filter)
    if protocol:
        stmt = stmt.where(IoTDevice.protocol == protocol)
    if keyword and keyword.strip():
        pat = f"%{keyword.strip()}%"
        stmt = stmt.where(
            IoTDevice.device_code.ilike(pat)
            | IoTDevice.name.ilike(pat)
            | IoTDevice.location.ilike(pat)
        )
    stmt = stmt.limit(limit).offset(offset)
    rows = list((await session.execute(stmt)).scalars().all())
    return [_dev_out(d) for d in rows]


@app.post("/api/v1/iot/devices", response_model=DeviceOut, status_code=status.HTTP_201_CREATED)
async def create_device(
    payload: DeviceCreate,
    session: AsyncSession = Depends(get_session),
) -> DeviceOut:
    exists = (
        await session.execute(select(IoTDevice).where(IoTDevice.device_code == payload.device_code))
    ).scalar_one_or_none()
    if exists is not None:
        raise HTTPException(status_code=409, detail=f"设备编码「{payload.device_code}」已存在")
    dev = IoTDevice(
        tenant_id=payload.tenant_id,
        product_id=payload.product_id or None,
        plugin_instance_id=payload.plugin_instance_id or None,
        device_code=payload.device_code.strip(),
        name=payload.name.strip(),
        category=payload.category.upper(),
        protocol=payload.protocol.upper(),
        location=payload.location,
        status="ONLINE",
        last_seen_at=datetime.now(UTC),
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
    session: AsyncSession = Depends(get_session),
) -> DeviceOut:
    dev = await session.get(IoTDevice, device_id)
    if dev is None:
        raise HTTPException(status_code=404, detail="设备不存在")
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
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    dev = await session.get(IoTDevice, device_id)
    if dev is None:
        raise HTTPException(status_code=404, detail="设备不存在")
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
    session: AsyncSession = Depends(get_session),
) -> TelemetryOut:
    dev = await session.get(IoTDevice, device_id)
    if dev is None:
        raise HTTPException(status_code=404, detail="设备不存在")
    dev.status = "ALARM" if payload.is_alarm else "ONLINE"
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


@app.get("/api/v1/iot/telemetry", response_model=list[TelemetryOut])
async def list_telemetry(
    request: Request,
    tenant_id: str | None = Query(default=None),
    device_id: str | None = Query(default=None),
    alarm_only: bool = Query(default=False),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_session),
) -> list[TelemetryOut]:
    effective_tid = tenant_id or request.headers.get("X-Tenant-Id") or None
    stmt = select(IoTTelemetry).order_by(desc(IoTTelemetry.recorded_at))
    if effective_tid:
        stmt = stmt.join(IoTDevice, IoTDevice.id == IoTTelemetry.device_id).where(
            IoTDevice.tenant_id == effective_tid
        )
    if device_id:
        stmt = stmt.where(IoTTelemetry.device_id == device_id)
    if alarm_only:
        stmt = stmt.where(IoTTelemetry.is_alarm.is_(True))
    rows = list((await session.execute(stmt.limit(limit).offset(offset))).scalars().all())
    row_dev_ids = {r.device_id for r in rows}
    devs: dict[str, tuple[str, str]] = {}
    if row_dev_ids:
        dev_rows = (
            await session.execute(
                select(IoTDevice.id, IoTDevice.device_code, IoTDevice.name).where(
                    IoTDevice.id.in_(row_dev_ids)
                )
            )
        ).all()
        devs = {did: (dcode, dname) for did, dcode, dname in dev_rows}
    return [
        TelemetryOut(
            id=r.id,
            device_id=r.device_id,
            device_code=devs.get(r.device_id, (None, None))[0],
            device_name=devs.get(r.device_id, (None, None))[1],
            metric_key=r.metric_key,
            metric_value=r.metric_value,
            unit=r.unit,
            is_alarm=r.is_alarm,
            payload_json=r.payload_json or {},
            recorded_at=r.recorded_at,
        )
        for r in rows
    ]


@app.post("/api/v1/iot/plugins/{plugin_code}/ingest")
async def ingest_via_plugin(
    plugin_code: str,
    raw_payload: dict[str, Any],
    request: Request,
) -> dict[str, Any]:
    """Multi-tenant high-throughput plugin decode + bounded LRU cache + async micro-batch writer."""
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
        str(r.get("device_code", "")).strip()
        for r in records
        if isinstance(r, dict) and r.get("device_code")
    }
    if not codes:
        return {"plugin_code": plugin_code, "devices_processed": 0, "metrics_written": 0, "alarms": 0}

    dev_map = await _meta_cache.get_devices_batch(codes)
    scoped_tenant_id = request.headers.get("X-Tenant-Id") or None

    now = datetime.now(UTC)
    devices_processed = 0
    metrics_written = 0
    alarms = 0
    rejected_cross_tenant = 0
    rows_to_insert: list[dict[str, Any]] = []
    shadow_updates: dict[str, tuple[dict[str, Any], str, datetime]] = {}

    for item in records:
        if not isinstance(item, dict):
            continue
        code = str(item.get("device_code", "")).strip()
        dev_info = dev_map.get(code)
        if dev_info is None:
            continue
        dev_id, dev_tenant_id, prod_id = dev_info
        # Multi-tenant anti-spoofing guard: reject cross-tenant writes when X-Tenant-Id is asserted
        if scoped_tenant_id and dev_tenant_id and dev_tenant_id != scoped_tenant_id:
            rejected_cross_tenant += 1
            continue
        props = item.get("properties") or {}
        if not isinstance(props, dict):
            continue
        tsl_schema = _meta_cache.products.get(prod_id) if prod_id else None
        any_alarm = False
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

    if rows_to_insert or shadow_updates:
        _batch_writer.enqueue(rows_to_insert, shadow_updates)

    return {
        "plugin_code": plugin_code,
        "devices_processed": devices_processed,
        "metrics_written": metrics_written,
        "alarms": alarms,
        "rejected_cross_tenant": rejected_cross_tenant,
    }
