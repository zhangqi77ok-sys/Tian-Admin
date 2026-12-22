"""Governance models: Separation of Duties (Static & Dynamic) and Temporary Delegations."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from iam_service.models.base import IAMBase, PortableJSON, new_id, utc_now


class SoDRuleType(StrEnum):
    STATIC_ROLE = "STATIC_ROLE"
    DYNAMIC_ACTION = "DYNAMIC_ACTION"


class EnforcementMode(StrEnum):
    BLOCK = "BLOCK"
    AUDIT_WARN = "AUDIT_WARN"


class DelegationStatus(StrEnum):
    ACTIVE = "ACTIVE"
    REVOKED = "REVOKED"
    EXPIRED = "EXPIRED"


class SoDRule(IAMBase):
    """Static role conflict rule or Dynamic action conflict rule (compiled into snapshots)."""

    __tablename__ = "iam_sod_rules"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    root_tenant_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    code: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    rule_type: Mapped[str] = mapped_column(
        String(32), nullable=False, default=SoDRuleType.STATIC_ROLE.value
    )
    conflict_items: Mapped[list[str]] = mapped_column(
        PortableJSON, nullable=False, default=list
    )
    enforcement_mode: Mapped[str] = mapped_column(
        String(32), nullable=False, default=EnforcementMode.BLOCK.value
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )

    __table_args__ = (
        UniqueConstraint("root_tenant_id", "code", name="uq_iam_sod_rules_root_code"),
    )


class Delegation(IAMBase):
    """Time-bounded permission delegation with optional safety certification parity enforcement."""

    __tablename__ = "iam_delegations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    root_tenant_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    tenant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("iam_tenants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    delegator_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("iam_users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    delegatee_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("iam_users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    scope_modules: Mapped[list[str]] = mapped_column(
        PortableJSON, nullable=False, default=list
    )
    required_cert_keys: Mapped[list[str]] = mapped_column(
        PortableJSON, nullable=False, default=list
    )
    require_same_cert: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    valid_from: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    valid_until: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default=DelegationStatus.ACTIVE.value
    )
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )

    __table_args__ = (
        Index("ix_iam_delegations_delegatee_status", "delegatee_id", "status"),
    )
