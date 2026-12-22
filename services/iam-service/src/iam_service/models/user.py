"""User identity, permission version, refresh session, and M2M API key models."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from iam_service.models.base import IAMBase, PortableJSON, TimestampMixin, new_id, utc_now


class UserType(StrEnum):
    INTERNAL = "INTERNAL"
    CONTRACTOR = "CONTRACTOR"
    SERVICE = "SERVICE"


class UserStatus(StrEnum):
    ACTIVE = "ACTIVE"
    DISABLED = "DISABLED"
    OFFBOARDED = "OFFBOARDED"
    LOCKED = "LOCKED"


class User(TimestampMixin, IAMBase):
    """IAM user identity supporting internal employees, external contractors, and service accounts."""

    __tablename__ = "iam_users"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("iam_tenants.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    root_tenant_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    dept_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("iam_departments.id", ondelete="SET NULL"), nullable=True
    )
    extra_dept_ids: Mapped[list[str]] = mapped_column(
        PortableJSON, nullable=False, default=list
    )
    site_ids: Mapped[list[str]] = mapped_column(PortableJSON, nullable=False, default=list)

    username: Mapped[str] = mapped_column(String(128), unique=True, nullable=False, index=True)
    display_name: Mapped[str] = mapped_column(String(200), nullable=False)
    is_super_admin: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    email_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    email_hash: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    phone_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    phone_hash: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)

    password_hash: Mapped[str | None] = mapped_column(String(256), nullable=True)

    user_type: Mapped[str] = mapped_column(
        String(32), nullable=False, default=UserType.INTERNAL.value
    )
    contractor_valid_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    safety_exam_passed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    mfa_secret_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    mfa_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    abac_certs: Mapped[dict[str, Any]] = mapped_column(
        PortableJSON, nullable=False, default=dict
    )

    oidc_provider: Mapped[str | None] = mapped_column(String(64), nullable=True)
    oidc_sub: Mapped[str | None] = mapped_column(String(256), nullable=True, index=True)

    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default=UserStatus.ACTIVE.value
    )

    __table_args__ = (
        UniqueConstraint("root_tenant_id", "username", name="uq_iam_users_root_username"),
        Index("ix_iam_users_tenant_status", "tenant_id", "status"),
    )


class UserPermVersion(IAMBase):
    """Monotonically incremented version per (user, root_tenant) for instant permission cache invalidation."""

    __tablename__ = "iam_user_perm_versions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("iam_users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    root_tenant_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    perm_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )

    __table_args__ = (
        UniqueConstraint("user_id", "root_tenant_id", name="uq_iam_user_perm_version"),
    )


class RefreshSession(IAMBase):
    """Server-side refresh session supporting rotation, reuse detection, step-up MFA, and instant kick-out."""

    __tablename__ = "iam_refresh_sessions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("iam_users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    root_tenant_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    effective_tenant_id: Mapped[str] = mapped_column(String(36), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(128), unique=True, nullable=False, index=True)
    family_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    is_revoked: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    mfa_verified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )


class ApiKey(IAMBase):
    """Scoped M2M / IoT / AI Agent API key."""

    __tablename__ = "iam_api_keys"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("iam_tenants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    root_tenant_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    key_prefix: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    key_hash: Mapped[str] = mapped_column(String(128), unique=True, nullable=False, index=True)
    scopes: Mapped[list[str]] = mapped_column(PortableJSON, nullable=False, default=list)
    actor_type: Mapped[str] = mapped_column(String(32), nullable=False, default="IOT")
    service_user_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("iam_users.id", ondelete="SET NULL"), nullable=True
    )
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
