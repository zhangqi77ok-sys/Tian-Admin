"""SQLAlchemy 2.0 ORM models for dedicated tian_iot_db database."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import uuid4

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.types import JSON


def _new_id() -> str:
    return str(uuid4())


PortableJSON = JSON().with_variant(JSONB(astext_type=Text()), "postgresql")


class IoTBase(DeclarativeBase):
    pass


class IoTPlugin(IoTBase):
    """Uploaded vendor protocol adapter plugin package (.zip with manifest.json + driver.py)."""

    __tablename__ = "iot_plugins"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    plugin_code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    version: Mapped[str] = mapped_column(String(32), nullable=False, default="1.0.0")
    protocol: Mapped[str] = mapped_column(String(32), nullable=False, default="CUSTOM")
    entry_point: Mapped[str] = mapped_column(String(128), nullable=False, default="driver:Driver")
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    manifest_json: Mapped[dict[str, Any]] = mapped_column(PortableJSON, nullable=False, default=dict)
    config_schema: Mapped[dict[str, Any]] = mapped_column(PortableJSON, nullable=False, default=dict)
    presence_policy: Mapped[dict[str, Any]] = mapped_column(PortableJSON, nullable=False, default=dict)
    package_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="ENABLED")
    error_msg: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class IoTPluginInstance(IoTBase):
    """Configured runtime instance of a protocol plugin (e.g., per park/gateway)."""

    __tablename__ = "iot_plugin_instances"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    plugin_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("iot_plugins.id", ondelete="CASCADE"), nullable=False, index=True
    )
    tenant_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    config_json: Mapped[dict[str, Any]] = mapped_column(PortableJSON, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="RUNNING")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class IoTProduct(IoTBase):
    """Product definition carrying the Thing Specification Language (TSL / 物模型)."""

    __tablename__ = "iot_products"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    product_code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    category: Mapped[str] = mapped_column(String(64), nullable=False, default="SENSOR")
    plugin_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("iot_plugins.id", ondelete="SET NULL"), nullable=True
    )
    tsl_schema: Mapped[dict[str, Any]] = mapped_column(PortableJSON, nullable=False, default=dict)
    presence_timeout_sec: Mapped[int | None] = mapped_column(Integer, nullable=True)
    report_interval_sec: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="ACTIVE")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class IoTDevice(IoTBase):
    __tablename__ = "iot_devices"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    tenant_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    product_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("iot_products.id", ondelete="SET NULL"), nullable=True
    )
    plugin_instance_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("iot_plugin_instances.id", ondelete="SET NULL"), nullable=True
    )
    device_code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    category: Mapped[str] = mapped_column(String(64), nullable=False, default="SENSOR")
    protocol: Mapped[str] = mapped_column(String(32), nullable=False, default="MQTT")
    location: Mapped[str | None] = mapped_column(String(200), nullable=True)
    gateway_code: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="OFFLINE")
    online_status: Mapped[str] = mapped_column(String(24), nullable=False, default="OFFLINE")
    alarm_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    shadow_reported: Mapped[dict[str, Any]] = mapped_column(PortableJSON, nullable=False, default=dict)
    shadow_desired: Mapped[dict[str, Any]] = mapped_column(PortableJSON, nullable=False, default=dict)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    meta_json: Mapped[dict[str, Any]] = mapped_column(PortableJSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class IoTTelemetry(IoTBase):
    __tablename__ = "iot_telemetry"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    device_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("iot_devices.id", ondelete="CASCADE"), nullable=False, index=True
    )
    metric_key: Mapped[str] = mapped_column(String(64), nullable=False)
    metric_value: Mapped[str] = mapped_column(String(128), nullable=False)
    unit: Mapped[str | None] = mapped_column(String(32), nullable=True)
    is_alarm: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    payload_json: Mapped[dict[str, Any]] = mapped_column(PortableJSON, nullable=False, default=dict)
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (Index("ix_iot_telemetry_device_time", "device_id", "recorded_at"),)


class IoTDeviceEvent(IoTBase):
    """TSL event reported by a device, stored separately from metric telemetry."""

    __tablename__ = "iot_device_events"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    device_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("iot_devices.id", ondelete="CASCADE"), nullable=False, index=True
    )
    event_code: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    event_name: Mapped[str] = mapped_column(String(128), nullable=False)
    level: Mapped[str] = mapped_column(String(16), nullable=False, default="WARN")
    params_json: Mapped[dict[str, Any]] = mapped_column(PortableJSON, nullable=False, default=dict)
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (Index("ix_iot_device_events_device_time", "device_id", "recorded_at"),)


class IoTServiceCall(IoTBase):
    """Operator-invoked TSL service call against a device."""

    __tablename__ = "iot_service_calls"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    device_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("iot_devices.id", ondelete="CASCADE"), nullable=False, index=True
    )
    service_code: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    service_name: Mapped[str] = mapped_column(String(128), nullable=False)
    call_type: Mapped[str] = mapped_column(String(16), nullable=False, default="async")
    params_json: Mapped[dict[str, Any]] = mapped_column(PortableJSON, nullable=False, default=dict)
    result_json: Mapped[dict[str, Any]] = mapped_column(PortableJSON, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="ACCEPTED")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (Index("ix_iot_service_calls_device_time", "device_id", "created_at"),)
