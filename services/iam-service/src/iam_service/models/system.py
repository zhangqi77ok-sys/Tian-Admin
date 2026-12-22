"""System management models: Tree Dictionaries, Menus, and Positions."""

from __future__ import annotations

from enum import StrEnum

from sqlalchemy import (
    Boolean,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from iam_service.models.base import IAMBase, TimestampMixin, new_id


class MenuType(StrEnum):
    DIR = "DIR"
    MENU = "MENU"
    BUTTON = "BUTTON"


class DictType(TimestampMixin, IAMBase):
    """Dictionary type definition supporting both flat and tree-structured dictionaries."""

    __tablename__ = "iam_dict_types"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    is_tree: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="ACTIVE")
    remark: Mapped[str] = mapped_column(Text, nullable=False, default="")


class DictItem(TimestampMixin, IAMBase):
    """Dictionary item entry supporting materialized-path hierarchical trees and UI tag colors."""

    __tablename__ = "iam_dict_items"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    dict_type_code: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("iam_dict_types.code", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    parent_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("iam_dict_items.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    path: Mapped[str] = mapped_column(String(512), nullable=False, index=True)
    label: Mapped[str] = mapped_column(String(200), nullable=False)
    value: Mapped[str] = mapped_column(String(128), nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    tag_color: Mapped[str] = mapped_column(String(32), nullable=False, default="default")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="ACTIVE")
    remark: Mapped[str] = mapped_column(Text, nullable=False, default="")

    __table_args__ = (
        UniqueConstraint("dict_type_code", "value", name="uq_iam_dict_items_type_value"),
        Index("ix_iam_dict_items_type_path", "dict_type_code", "path"),
    )


class Menu(TimestampMixin, IAMBase):
    """Hierarchical navigation menu (DIR / MENU / BUTTON) bound to permission codes."""

    __tablename__ = "iam_menus"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    parent_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("iam_menus.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    menu_type: Mapped[str] = mapped_column(
        String(16), nullable=False, default=MenuType.MENU.value
    )
    title: Mapped[str] = mapped_column(String(128), nullable=False)
    route_key: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    route_path: Mapped[str | None] = mapped_column(String(256), nullable=True)
    icon: Mapped[str | None] = mapped_column(String(64), nullable=True)
    perm_code: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    visible: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="ACTIVE")


class RoleMenu(IAMBase):
    """Explicit many-to-many binding between Role and Menu."""

    __tablename__ = "iam_role_menus"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    role_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("iam_roles.id", ondelete="CASCADE"), nullable=False, index=True
    )
    menu_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("iam_menus.id", ondelete="CASCADE"), nullable=False, index=True
    )

    __table_args__ = (
        UniqueConstraint("role_id", "menu_id", name="uq_iam_role_menus"),
    )


class TenantMenu(IAMBase):
    """Allowed menu/button ceiling allocated directly to a Tenant (composite PK)."""

    __tablename__ = "iam_tenant_menus"

    tenant_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("iam_tenants.id", ondelete="CASCADE"),
        primary_key=True,
        index=True,
    )
    menu_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("iam_menus.id", ondelete="CASCADE"),
        primary_key=True,
        index=True,
    )


class Position(TimestampMixin, IAMBase):
    """Tenant-scoped organizational job position / post (e.g., 专职安全员, 厂长)."""

    __tablename__ = "iam_positions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("iam_tenants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    root_tenant_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    code: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="ACTIVE")
    remark: Mapped[str] = mapped_column(Text, nullable=False, default="")

    __table_args__ = (
        UniqueConstraint("tenant_id", "code", name="uq_iam_positions_tenant_code"),
    )


class UserPosition(IAMBase):
    """Many-to-many binding between User and Position."""

    __tablename__ = "iam_user_positions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("iam_users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    position_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("iam_positions.id", ondelete="CASCADE"), nullable=False, index=True
    )

    __table_args__ = (
        UniqueConstraint("user_id", "position_id", name="uq_iam_user_positions"),
    )
