"""Tamper-evident append-only audit log model with SHA-256 hash chaining."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, Index, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from iam_service.models.base import IAMBase, PortableJSON, new_id, utc_now


class AuditLog(IAMBase):
    """Immutable tamper-evident audit entry chained per tenant via SHA-256."""

    __tablename__ = "iam_audit_logs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    seq_no: Mapped[int] = mapped_column(Integer, nullable=False)
    tenant_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    root_tenant_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    actor_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    actor_type: Mapped[str] = mapped_column(String(32), nullable=False, default="HUMAN")
    action: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    resource_type: Mapped[str] = mapped_column(String(64), nullable=False)
    resource_id: Mapped[str] = mapped_column(String(64), nullable=False)
    is_cross_tenant: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    target_tenant_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    trace_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    before_snapshot: Mapped[dict[str, Any] | None] = mapped_column(PortableJSON, nullable=True)
    after_snapshot: Mapped[dict[str, Any] | None] = mapped_column(PortableJSON, nullable=True)
    prev_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    entry_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )

    __table_args__ = (
        UniqueConstraint("tenant_id", "seq_no", name="uq_iam_audit_logs_tenant_seq"),
        Index("ix_iam_audit_logs_tenant_created", "tenant_id", "created_at"),
    )
