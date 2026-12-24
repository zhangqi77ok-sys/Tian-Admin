"""ORM models for form-service: versioned definitions, elastic-slot records, and Transactional Outbox."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    Index,
    Integer,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

PortableJSON = JSON().with_variant(JSONB(), "postgresql")


def new_id() -> str:
    return str(uuid.uuid4())


class FormBase(DeclarativeBase):
    """Dedicated declarative base for form-service (decoupled from IAM catalog DB)."""


class FormDefinition(FormBase):
    """Versioned dynamic form schema with elastic slot mapping and safe formula rules."""

    __tablename__ = "form_definitions"
    __table_args__ = (
        UniqueConstraint("tenant_id", "form_key", "version", name="uq_form_def_tenant_key_ver"),
        Index("ix_form_def_root_key", "root_tenant_id", "form_key"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    root_tenant_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    form_key: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    category: Mapped[str] = mapped_column(String(64), nullable=False, default="GENERAL")
    json_schema: Mapped[dict[str, Any]] = mapped_column(PortableJSON, nullable=False, default=dict)
    ui_schema: Mapped[dict[str, Any]] = mapped_column(PortableJSON, nullable=False, default=dict)
    index_mapping: Mapped[dict[str, Any]] = mapped_column(PortableJSON, nullable=False, default=dict)
    formula_rules: Mapped[dict[str, str]] = mapped_column(PortableJSON, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="DRAFT", index=True)
    created_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class FormRecord(FormBase):
    """High-volume dynamic form record: fixed columns + elastic index slots + JSONB payload."""

    __tablename__ = "form_records"
    __table_args__ = (
        Index("ix_form_rec_tenant_key_created", "tenant_id", "form_key", "created_at"),
        Index("ix_form_rec_tenant_str1", "tenant_id", "form_key", "str_1"),
        Index("ix_form_rec_tenant_num1", "tenant_id", "form_key", "num_1"),
        Index("ix_form_rec_tenant_dt1", "tenant_id", "form_key", "dt_1"),
        Index("ix_form_rec_wf_inst", "workflow_inst_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    root_tenant_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    form_def_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    form_key: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    form_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    record_no: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    biz_status: Mapped[str] = mapped_column(String(32), nullable=False, default="DRAFT", index=True)
    workflow_inst_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    reporter_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    form_data: Mapped[dict[str, Any]] = mapped_column(PortableJSON, nullable=False, default=dict)

    # Elastic string index slots (B-Tree filterable & sortable)
    str_1: Mapped[str | None] = mapped_column(String(255), nullable=True)
    str_2: Mapped[str | None] = mapped_column(String(255), nullable=True)
    str_3: Mapped[str | None] = mapped_column(String(255), nullable=True)
    str_4: Mapped[str | None] = mapped_column(String(255), nullable=True)
    str_5: Mapped[str | None] = mapped_column(String(255), nullable=True)
    str_6: Mapped[str | None] = mapped_column(String(255), nullable=True)
    str_7: Mapped[str | None] = mapped_column(String(255), nullable=True)
    str_8: Mapped[str | None] = mapped_column(String(255), nullable=True)
    str_9: Mapped[str | None] = mapped_column(String(255), nullable=True)
    str_10: Mapped[str | None] = mapped_column(String(255), nullable=True)

    # Elastic numeric index slots (range queries & sorting)
    num_1: Mapped[float | None] = mapped_column(Float, nullable=True)
    num_2: Mapped[float | None] = mapped_column(Float, nullable=True)
    num_3: Mapped[float | None] = mapped_column(Float, nullable=True)
    num_4: Mapped[float | None] = mapped_column(Float, nullable=True)
    num_5: Mapped[float | None] = mapped_column(Float, nullable=True)

    # Elastic datetime index slots (ISO-8601 UTC range queries)
    dt_1: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    dt_2: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    dt_3: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    dt_4: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    dt_5: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    row_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class FormOutboxEvent(FormBase):
    """Transactional Outbox table guaranteeing zero-loss event publishing."""

    __tablename__ = "form_outbox_events"
    __table_args__ = (Index("ix_form_outbox_pub_created", "published", "created_at"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    root_tenant_id: Mapped[str] = mapped_column(String(36), nullable=False)
    subject: Mapped[str] = mapped_column(String(128), nullable=False)
    payload_json: Mapped[dict[str, Any]] = mapped_column(PortableJSON, nullable=False, default=dict)
    published: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
