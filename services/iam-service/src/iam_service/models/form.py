"""Dynamic form definition and record ORM models."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from iam_service.models.base import IAMBase, PortableJSON, new_id


class FormDefinition(IAMBase):
    """Versioned JSON Schema dynamic form definition (Formily-compatible)."""

    __tablename__ = "sys_form_definitions"
    __table_args__ = (
        UniqueConstraint("tenant_id", "form_key", "version", name="uq_sys_form_def_tenant_key_ver"),
        Index("ix_sys_form_def_root_key", "root_tenant_id", "form_key"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("iam_tenants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    root_tenant_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    form_key: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    category: Mapped[str] = mapped_column(String(64), nullable=False, default="GENERAL")
    json_schema: Mapped[dict] = mapped_column(PortableJSON, nullable=False, default=dict)
    ui_schema: Mapped[dict] = mapped_column(PortableJSON, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="DRAFT", index=True)
    created_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class FormRecord(IAMBase):
    """Submitted instance of a dynamic form storing JSONB payload and workflow status."""

    __tablename__ = "sys_form_records"
    __table_args__ = (
        Index("ix_sys_form_rec_tenant_key", "tenant_id", "form_key", "created_at"),
        Index("ix_sys_form_rec_wf_inst", "workflow_inst_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("iam_tenants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    root_tenant_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    form_def_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("sys_form_definitions.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    form_key: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    form_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    record_no: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    biz_status: Mapped[str] = mapped_column(String(32), nullable=False, default="DRAFT", index=True)
    workflow_inst_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    reporter_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    form_data: Mapped[dict] = mapped_column(PortableJSON, nullable=False, default=dict)
    row_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
