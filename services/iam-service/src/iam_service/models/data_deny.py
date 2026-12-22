"""Explicit Deny Override data-permission rules (ROLE / POSITION / USER)."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from iam_service.models.base import IAMBase, PortableJSON, new_id


class DataDenyRule(IAMBase):
    """Explicit deny rule overriding allow-list scopes/fields for a Role, Position, or User."""

    __tablename__ = "iam_data_deny_rules"
    __table_args__ = (
        Index("ix_iam_deny_subject", "subject_type", "subject_id", "is_enabled"),
        Index("ix_iam_deny_tenant_mod", "tenant_id", "module_key"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("iam_tenants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    root_tenant_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    subject_type: Mapped[str] = mapped_column(
        String(16), nullable=False, index=True
    )  # ROLE | POSITION | USER
    subject_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    module_key: Mapped[str] = mapped_column(String(64), nullable=False, default="*")
    rule_type: Mapped[str] = mapped_column(
        String(16), nullable=False, default="ROW_SCOPE"
    )  # ROW_SCOPE | FIELD | CONDITION
    target_spec: Mapped[dict] = mapped_column(PortableJSON, nullable=False, default=dict)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    is_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
