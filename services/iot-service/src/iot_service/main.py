"""Standalone FastAPI app for Tian-Admin IoT Service (devices, telemetry & alarms)."""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from iot_service.models import IoTBase, IoTDevice, IoTTelemetry
from iot_service.nacos_client import IoTNacosClient

DATABASE_URL = os.getenv(
    "IOT_DATABASE_URL",
    "postgresql+asyncpg://ehs:ehs_dev_password@postgres:5432/ehs_iam_catalog_db",
)

engine = create_async_engine(DATABASE_URL, pool_pre_ping=True)
SessionLocal = async_sessionmaker(engine, expire_on_commit=False)


async def get_session() -> AsyncIterator[AsyncSession]:
    async with SessionLocal() as session:
        yield session


class DeviceCreate(BaseModel):
    tenant_id: str | None = None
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


class DeviceOut(BaseModel):
    id: str
    tenant_id: str | None
    device_code: str
    name: str
    category: str
    protocol: str
    location: str | None
    status: str
    is_enabled: bool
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


def _dev_out(d: IoTDevice) -> DeviceOut:
    return DeviceOut(
        id=d.id,
        tenant_id=d.tenant_id,
        device_code=d.device_code,
        name=d.name,
        category=d.category,
        protocol=d.protocol,
        location=d.location,
        status=d.status,
        is_enabled=d.is_enabled,
        last_seen_at=d.last_seen_at,
        meta_json=d.meta_json or {},
        created_at=d.created_at,
    )


async def _seed_demo_devices() -> None:
    async with SessionLocal() as session:
        cnt = int((await session.execute(select(func.count(IoTDevice.id)))).scalar_one())
        if cnt > 0:
            return
        now = datetime.now(UTC)
        d1 = IoTDevice(
            device_code="IOT-TEMP-001",
            name="1号机房温湿度传感器",
            category="SENSOR",
            protocol="MQTT",
            location="A栋 2F 核心机房",
            status="ONLINE",
            last_seen_at=now,
        )
        d2 = IoTDevice(
            device_code="IOT-PWR-002",
            name="总配电智能电表",
            category="METER",
            protocol="MODBUS_TCP",
            location="地下室 配电间",
            status="ONLINE",
            last_seen_at=now,
        )
        session.add_all([d1, d2])
        await session.flush()
        session.add_all(
            [
                IoTTelemetry(
                    device_id=d1.id,
                    metric_key="temperature",
                    metric_value="23.4",
                    unit="°C",
                    is_alarm=False,
                ),
                IoTTelemetry(
                    device_id=d2.id,
                    metric_key="power_kw",
                    metric_value="148.6",
                    unit="kW",
                    is_alarm=False,
                ),
            ]
        )
        await session.commit()


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    async with engine.begin() as conn:
        await conn.run_sync(IoTBase.metadata.create_all)
    await _seed_demo_devices()
    nacos = None
    if os.getenv("NACOS_ENABLED", "false").lower() == "true":
        nacos = IoTNacosClient(
            server_addr=os.getenv("NACOS_SERVER_ADDR", "http://nacos:8848"),
            port=int(os.getenv("IOT_PORT", "8002")),
            group=os.getenv("NACOS_GROUP", "DEFAULT_GROUP"),
        )
        nacos.start()
    try:
        yield
    finally:
        if nacos is not None:
            await nacos.stop()
        await engine.dispose()


app = FastAPI(title="Tian-Admin IoT Microservice", version="0.1.0", lifespan=lifespan)


@app.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok", "service": "iot-service"}


@app.get("/api/v1/iot/summary")
async def get_summary(session: AsyncSession = Depends(get_session)) -> dict[str, int]:
    total = int((await session.execute(select(func.count(IoTDevice.id)))).scalar_one())
    online = int(
        (
            await session.execute(
                select(func.count(IoTDevice.id)).where(IoTDevice.status == "ONLINE")
            )
        ).scalar_one()
    )
    alarms = int(
        (
            await session.execute(
                select(func.count(IoTTelemetry.id)).where(IoTTelemetry.is_alarm.is_(True))
            )
        ).scalar_one()
    )
    telemetry_cnt = int((await session.execute(select(func.count(IoTTelemetry.id)))).scalar_one())
    return {
        "total_devices": total,
        "online_devices": online,
        "offline_devices": max(0, total - online),
        "alarm_count": alarms,
        "telemetry_count": telemetry_cnt,
    }


@app.get("/api/v1/iot/devices", response_model=list[DeviceOut])
async def list_devices(
    keyword: str | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    protocol: str | None = Query(default=None),
    session: AsyncSession = Depends(get_session),
) -> list[DeviceOut]:
    stmt = select(IoTDevice).order_by(desc(IoTDevice.created_at))
    if status_filter:
        stmt = stmt.where(IoTDevice.status == status_filter)
    if protocol:
        stmt = stmt.where(IoTDevice.protocol == protocol)
    rows = list((await session.execute(stmt)).scalars().all())
    if keyword:
        kw = keyword.strip().lower()
        rows = [
            d
            for d in rows
            if kw in f"{d.device_code} {d.name} {d.location or ''}".lower()
        ]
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
    for field in ("name", "category", "protocol", "location", "status", "is_enabled"):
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
    device_id: str | None = Query(default=None),
    alarm_only: bool = Query(default=False),
    limit: int = Query(default=100, ge=1, le=500),
    session: AsyncSession = Depends(get_session),
) -> list[TelemetryOut]:
    stmt = select(IoTTelemetry).order_by(desc(IoTTelemetry.recorded_at)).limit(limit)
    if device_id:
        stmt = stmt.where(IoTTelemetry.device_id == device_id)
    if alarm_only:
        stmt = stmt.where(IoTTelemetry.is_alarm.is_(True))
    rows = list((await session.execute(stmt)).scalars().all())
    devs = {
        d.id: (d.device_code, d.name)
        for d in (await session.execute(select(IoTDevice))).scalars().all()
    }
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
