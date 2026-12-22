"""Add Tree Dictionaries, Menus, Positions, Platform Tenant #1, Super Admin, and globally unique username.

Revision ID: 20261219_0002
Revises: 20260401_0001
Create Date: 2026-12-19 23:35:00+00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261219_0002"
down_revision: str | None = "20260401_0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    is_pg = bind.dialect.name == "postgresql"

    # 1. Extend iam_tenants with tenant_no & is_platform
    op.add_column("iam_tenants", sa.Column("tenant_no", sa.Integer(), nullable=True))
    op.add_column(
        "iam_tenants",
        sa.Column("is_platform", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.create_index("ix_iam_tenants_tenant_no", "iam_tenants", ["tenant_no"], unique=True)

    # 2. Extend iam_users with is_super_admin & globally unique username index
    op.add_column(
        "iam_users",
        sa.Column("is_super_admin", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.create_index("uq_iam_users_username", "iam_users", ["username"], unique=True)

    # 3. iam_dict_types
    op.create_table(
        "iam_dict_types",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("code", sa.String(64), nullable=False, unique=True),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("is_tree", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("status", sa.String(32), nullable=False, server_default="ACTIVE"),
        sa.Column("remark", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_iam_dict_types_code", "iam_dict_types", ["code"], unique=True)

    # 4. iam_dict_items
    op.create_table(
        "iam_dict_items",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "dict_type_code",
            sa.String(64),
            sa.ForeignKey("iam_dict_types.code", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "parent_id",
            sa.String(36),
            sa.ForeignKey("iam_dict_items.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column("path", sa.String(512), nullable=False),
        sa.Column("label", sa.String(200), nullable=False),
        sa.Column("value", sa.String(128), nullable=False),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("tag_color", sa.String(32), nullable=False, server_default="default"),
        sa.Column("status", sa.String(32), nullable=False, server_default="ACTIVE"),
        sa.Column("remark", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("dict_type_code", "value", name="uq_iam_dict_items_type_value"),
    )
    op.create_index(
        "ix_iam_dict_items_type_path", "iam_dict_items", ["dict_type_code", "path"]
    )
    if is_pg:
        op.execute(
            "CREATE INDEX ix_iam_dict_items_path_ltree_gist "
            "ON iam_dict_items USING GIST (text2ltree(path::text))"
        )

    # 5. iam_menus
    op.create_table(
        "iam_menus",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "parent_id",
            sa.String(36),
            sa.ForeignKey("iam_menus.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column("menu_type", sa.String(16), nullable=False, server_default="MENU"),
        sa.Column("title", sa.String(128), nullable=False),
        sa.Column("route_key", sa.String(64), nullable=True),
        sa.Column("route_path", sa.String(256), nullable=True),
        sa.Column("icon", sa.String(64), nullable=True),
        sa.Column("perm_code", sa.String(128), nullable=True),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("visible", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("status", sa.String(32), nullable=False, server_default="ACTIVE"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_iam_menus_parent_id", "iam_menus", ["parent_id"])
    op.create_index("ix_iam_menus_route_key", "iam_menus", ["route_key"])
    op.create_index("ix_iam_menus_perm_code", "iam_menus", ["perm_code"])

    # 6. iam_role_menus
    op.create_table(
        "iam_role_menus",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "role_id",
            sa.String(36),
            sa.ForeignKey("iam_roles.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "menu_id",
            sa.String(36),
            sa.ForeignKey("iam_menus.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.UniqueConstraint("role_id", "menu_id", name="uq_iam_role_menus"),
    )

    # 7. iam_positions
    op.create_table(
        "iam_positions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "tenant_id",
            sa.String(36),
            sa.ForeignKey("iam_tenants.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("root_tenant_id", sa.String(36), nullable=False),
        sa.Column("code", sa.String(64), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("status", sa.String(32), nullable=False, server_default="ACTIVE"),
        sa.Column("remark", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("tenant_id", "code", name="uq_iam_positions_tenant_code"),
    )
    op.create_index("ix_iam_positions_tenant_id", "iam_positions", ["tenant_id"])
    op.create_index("ix_iam_positions_root_tenant_id", "iam_positions", ["root_tenant_id"])

    # 8. iam_user_positions
    op.create_table(
        "iam_user_positions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "user_id",
            sa.String(36),
            sa.ForeignKey("iam_users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "position_id",
            sa.String(36),
            sa.ForeignKey("iam_positions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.UniqueConstraint("user_id", "position_id", name="uq_iam_user_positions"),
    )


def downgrade() -> None:
    op.drop_table("iam_user_positions")
    op.drop_table("iam_positions")
    op.drop_table("iam_role_menus")
    op.drop_table("iam_menus")
    op.drop_table("iam_dict_items")
    op.drop_table("iam_dict_types")
    op.drop_index("uq_iam_users_username", table_name="iam_users")
    op.drop_column("iam_users", "is_super_admin")
    op.drop_index("ix_iam_tenants_tenant_no", table_name="iam_tenants")
    op.drop_column("iam_tenants", "is_platform")
    op.drop_column("iam_tenants", "tenant_no")
