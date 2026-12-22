"""Tenant hierarchy and sharding routing metadata model."""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from sqlalchemy import Boolean, ForeignKey, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from iam_service.models.base import IAMBase, PortableJSON, TimestampMixin, new_id


class TenantType(StrEnum):
    GROUP = "GROUP"
    SUBSIDIARY = "SUBSIDIARY"
    PLANT = "PLANT"


class IsolationMode(StrEnum):
    SHARED_ROW = "SHARED_ROW"
    DEDICATED_SCHEMA = "DEDICATED_SCHEMA"
    DEDICATED_DB = "DEDICATED_DB"


class TenantStatus(StrEnum):
    ACTIVE = "ACTIVE"
    SUSPENDED = "SUSPENDED"
    DELETED = "DELETED"


class Tenant(TimestampMixin, IAMBase):
    """Infinite-depth tenant hierarchy (Group -> Subsidiary -> Plant) with co-located shard routing."""

    __tablename__ = "iam_tenants"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    tenant_no: Mapped[int | None] = mapped_column(Integer, unique=True, nullable=True, index=True)
    is_platform: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    tenant_type: Mapped[str] = mapped_column(
        String(32), nullable=False, default=TenantType.GROUP.value
    )
    parent_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("iam_tenants.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    root_tenant_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    path: Mapped[str] = mapped_column(String(512), unique=True, nullable=False, index=True)
    depth: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    isolation_mode: Mapped[str] = mapped_column(
        String(32), nullable=False, default=IsolationMode.SHARED_ROW.value
    )
    db_shard_key: Mapped[str] = mapped_column(String(64), nullable=False, default="shard_01")
    schema_name: Mapped[str | None] = mapped_column(String(64), nullable=True)
    vector_namespace: Mapped[str | None] = mapped_column(String(128), nullable=True)

    feature_flags: Mapped[list[str]] = mapped_column(
        PortableJSON, nullable=False, default=list
    )
    allow_group_drilldown: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default=TenantStatus.ACTIVE.value
    )
    quotas: Mapped[dict[str, Any]] = mapped_column(PortableJSON, nullable=False, default=dict)

    __table_args__ = (
        Index("ix_iam_tenants_root_path", "root_tenant_id", "path"),
    )
