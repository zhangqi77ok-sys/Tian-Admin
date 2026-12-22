"""RBAC, 8-level DataScope, Field Policy, and scoped UserRole assignment models."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any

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
from tian_auth_sdk.contracts import DataScopeType, RiskTier

from iam_service.models.base import IAMBase, PortableJSON, TimestampMixin, new_id, utc_now


class PermType(StrEnum):
    MENU = "MENU"
    BUTTON = "BUTTON"
    API = "API"
    MCP_TOOL = "MCP_TOOL"


class Permission(IAMBase):
    """Canonical permission catalog entry across EHS microservices and AI MCP tools."""

    __tablename__ = "iam_permissions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    code: Mapped[str] = mapped_column(String(128), unique=True, nullable=False, index=True)
    service_name: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    perm_type: Mapped[str] = mapped_column(
        String(32), nullable=False, default=PermType.API.value
    )
    risk_tier: Mapped[str] = mapped_column(
        String(32), nullable=False, default=RiskTier.L0_READ.value
    )
    package_feature_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )


class Role(TimestampMixin, IAMBase):
    """Tenant-scoped role or Group-level push-down role template."""

    __tablename__ = "iam_roles"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("iam_tenants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    root_tenant_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    code: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    is_template: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    source_template_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    field_mask_policy: Mapped[dict[str, Any]] = mapped_column(
        PortableJSON, nullable=False, default=dict
    )
    is_system: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")

    __table_args__ = (
        UniqueConstraint("tenant_id", "code", name="uq_iam_roles_tenant_code"),
    )


class RolePermission(IAMBase):
    """Many-to-many binding between Role and Permission."""

    __tablename__ = "iam_role_permissions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    role_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("iam_roles.id", ondelete="CASCADE"), nullable=False, index=True
    )
    permission_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("iam_permissions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    __table_args__ = (
        UniqueConstraint("role_id", "permission_id", name="uq_iam_role_permissions"),
    )


class RoleDataScope(IAMBase):
    """Per-module 8-level DataScope rule attached to a Role."""

    __tablename__ = "iam_role_data_scopes"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    role_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("iam_roles.id", ondelete="CASCADE"), nullable=False, index=True
    )
    module_key: Mapped[str] = mapped_column(String(64), nullable=False, default="hazard")
    scope_type: Mapped[str] = mapped_column(
        String(32), nullable=False, default=DataScopeType.SELF.value
    )
    custom_tenant_ids: Mapped[list[str]] = mapped_column(
        PortableJSON, nullable=False, default=list
    )
    custom_dept_ids: Mapped[list[str]] = mapped_column(
        PortableJSON, nullable=False, default=list
    )
    custom_site_ids: Mapped[list[str]] = mapped_column(
        PortableJSON, nullable=False, default=list
    )
    abac_expr: Mapped[dict[str, Any] | None] = mapped_column(PortableJSON, nullable=True)

    __table_args__ = (
        UniqueConstraint("role_id", "module_key", name="uq_iam_role_data_scopes_module"),
    )


class UserRole(IAMBase):
    """Scoped assignment of a Role to a User with subtree path boundary and optional expiry."""

    __tablename__ = "iam_user_roles"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("iam_users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    role_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("iam_roles.id", ondelete="CASCADE"), nullable=False, index=True
    )
    tenant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("iam_tenants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    granted_scope_path: Mapped[str] = mapped_column(String(512), nullable=False, index=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    granted_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )

    __table_args__ = (
        UniqueConstraint("user_id", "role_id", "tenant_id", name="uq_iam_user_roles"),
        Index("ix_iam_user_roles_user_path", "user_id", "granted_scope_path"),
    )
