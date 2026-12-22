"""Add iam_storage_configs and iam_stored_files for multi-provider dynamic uploads.

Revision ID: 20261222_0006
Revises: 20261222_0005
Create Date: 2026-12-22 20:45:00+00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20261222_0006"
down_revision: str | None = "20261222_0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _json_type() -> sa.types.TypeEngine:
    return sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def upgrade() -> None:
    op.create_table(
        "iam_storage_configs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("code", sa.String(64), nullable=False, unique=True),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("provider_type", sa.String(32), nullable=False, server_default="LOCAL"),
        sa.Column("endpoint", sa.String(512), nullable=True),
        sa.Column("region", sa.String(64), nullable=True),
        sa.Column("bucket", sa.String(128), nullable=True),
        sa.Column("base_prefix", sa.String(256), nullable=False, server_default="uploads"),
        sa.Column("access_key", sa.String(256), nullable=True),
        sa.Column("secret_key_enc", sa.Text(), nullable=True),
        sa.Column("custom_domain", sa.String(512), nullable=True),
        sa.Column("config_json", _json_type(), nullable=False, server_default="{}"),
        sa.Column("is_default", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("is_enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("remark", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )
    op.create_index("ix_iam_storage_configs_code", "iam_storage_configs", ["code"], unique=True)

    op.create_table(
        "iam_stored_files",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(36), nullable=True),
        sa.Column("root_tenant_id", sa.String(36), nullable=True),
        sa.Column(
            "storage_config_id",
            sa.String(36),
            sa.ForeignKey("iam_storage_configs.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("provider_type", sa.String(32), nullable=False),
        sa.Column("bucket", sa.String(128), nullable=True),
        sa.Column("object_key", sa.String(512), nullable=False),
        sa.Column("biz_type", sa.String(64), nullable=False, server_default="GENERAL"),
        sa.Column("biz_id", sa.String(128), nullable=True),
        sa.Column("original_name", sa.String(255), nullable=False),
        sa.Column(
            "content_type",
            sa.String(128),
            nullable=False,
            server_default="application/octet-stream",
        ),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("uploaded_by", sa.String(64), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )
    op.create_index("ix_iam_stored_files_tenant_id", "iam_stored_files", ["tenant_id"])
    op.create_index("ix_iam_stored_files_root_tenant_id", "iam_stored_files", ["root_tenant_id"])
    op.create_index("ix_iam_stored_files_config_id", "iam_stored_files", ["storage_config_id"])
    op.create_index("ix_iam_stored_files_biz", "iam_stored_files", ["biz_type", "biz_id"])


def downgrade() -> None:
    op.drop_index("ix_iam_stored_files_biz", table_name="iam_stored_files")
    op.drop_index("ix_iam_stored_files_config_id", table_name="iam_stored_files")
    op.drop_index("ix_iam_stored_files_root_tenant_id", table_name="iam_stored_files")
    op.drop_index("ix_iam_stored_files_tenant_id", table_name="iam_stored_files")
    op.drop_table("iam_stored_files")
    op.drop_index("ix_iam_storage_configs_code", table_name="iam_storage_configs")
    op.drop_table("iam_storage_configs")
