"""Dual-tree organizational models: Administrative Department Tree & Physical Safety Site Grid Tree."""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from sqlalchemy import ForeignKey, Index, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from iam_service.models.base import IAMBase, PortableJSON, TimestampMixin, new_id


class RiskGrade(StrEnum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


class Department(TimestampMixin, IAMBase):
    """Administrative department hierarchy within a tenant."""

    __tablename__ = "iam_departments"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("iam_tenants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    root_tenant_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    code: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    parent_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("iam_departments.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    dept_path: Mapped[str] = mapped_column(String(512), nullable=False, index=True)
    depth: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="ACTIVE")

    __table_args__ = (
        UniqueConstraint("tenant_id", "code", name="uq_iam_departments_tenant_code"),
        Index("ix_iam_departments_tenant_path", "tenant_id", "dept_path"),
    )


class SiteGrid(TimestampMixin, IAMBase):
    """EHS physical safety site grid hierarchy (Plant -> Workshop -> Production Line -> Risk Zone)."""

    __tablename__ = "iam_site_grids"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("iam_tenants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    root_tenant_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    code: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    parent_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("iam_site_grids.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    site_path: Mapped[str] = mapped_column(String(512), nullable=False, index=True)
    depth: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    risk_grade: Mapped[str] = mapped_column(
        String(32), nullable=False, default=RiskGrade.LOW.value
    )
    geo_fence: Mapped[dict[str, Any] | None] = mapped_column(PortableJSON, nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="ACTIVE")

    __table_args__ = (
        UniqueConstraint("tenant_id", "code", name="uq_iam_site_grids_tenant_code"),
        Index("ix_iam_site_grids_tenant_path", "tenant_id", "site_path"),
    )
