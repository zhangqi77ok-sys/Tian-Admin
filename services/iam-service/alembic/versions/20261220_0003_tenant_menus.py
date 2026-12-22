"""Add iam_tenant_menus ceiling table for direct Tenant -> Menu allocation.

Revision ID: 20261220_0003
Revises: 20261219_0002
Create Date: 2026-12-20 19:58:00+00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261220_0003"
down_revision: str | None = "20261219_0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "iam_tenant_menus",
        sa.Column(
            "tenant_id",
            sa.String(36),
            sa.ForeignKey("iam_tenants.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "menu_id",
            sa.String(36),
            sa.ForeignKey("iam_menus.id", ondelete="CASCADE"),
            primary_key=True,
        ),
    )
    op.create_index("ix_iam_tenant_menus_tenant_id", "iam_tenant_menus", ["tenant_id"])
    op.create_index("ix_iam_tenant_menus_menu_id", "iam_tenant_menus", ["menu_id"])


def downgrade() -> None:
    op.drop_index("ix_iam_tenant_menus_menu_id", table_name="iam_tenant_menus")
    op.drop_index("ix_iam_tenant_menus_tenant_id", table_name="iam_tenant_menus")
    op.drop_table("iam_tenant_menus")
