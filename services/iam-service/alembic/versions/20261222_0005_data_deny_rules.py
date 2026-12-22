"""Add iam_data_deny_rules table for Explicit Deny Override across ROLE/POSITION/USER.

Revision ID: 20261222_0005
Revises: 20261220_0004
Create Date: 2026-12-22 20:18:00+00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20261222_0005"
down_revision: str | None = "20261220_0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _json_type() -> sa.types.TypeEngine:
    return sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def upgrade() -> None:
    op.create_table(
        "iam_data_deny_rules",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "tenant_id",
            sa.String(36),
            sa.ForeignKey("iam_tenants.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("root_tenant_id", sa.String(36), nullable=False),
        sa.Column("subject_type", sa.String(16), nullable=False),
        sa.Column("subject_id", sa.String(36), nullable=False),
        sa.Column("module_key", sa.String(64), nullable=False, server_default="*"),
        sa.Column("rule_type", sa.String(16), nullable=False, server_default="ROW_SCOPE"),
        sa.Column("target_spec", _json_type(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("is_enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_iam_data_deny_rules_tenant_id", "iam_data_deny_rules", ["tenant_id"])
    op.create_index("ix_iam_data_deny_rules_root_tenant_id", "iam_data_deny_rules", ["root_tenant_id"])
    op.create_index("ix_iam_data_deny_rules_subject_type", "iam_data_deny_rules", ["subject_type"])
    op.create_index("ix_iam_data_deny_rules_subject_id", "iam_data_deny_rules", ["subject_id"])
    op.create_index("ix_iam_data_deny_rules_is_enabled", "iam_data_deny_rules", ["is_enabled"])
    op.create_index(
        "ix_iam_deny_subject", "iam_data_deny_rules", ["subject_type", "subject_id", "is_enabled"]
    )
    op.create_index("ix_iam_deny_tenant_mod", "iam_data_deny_rules", ["tenant_id", "module_key"])


def downgrade() -> None:
    op.drop_table("iam_data_deny_rules")
