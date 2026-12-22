"""Add dynamic form (sys_form_*) and workflow engine (wf_*) tables.

Revision ID: 20261220_0004
Revises: 20261220_0003
Create Date: 2026-12-20 21:15:00+00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20261220_0004"
down_revision: str | None = "20261220_0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _json_type() -> sa.types.TypeEngine:
    return sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def upgrade() -> None:
    op.create_table(
        "sys_form_definitions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "tenant_id",
            sa.String(36),
            sa.ForeignKey("iam_tenants.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("root_tenant_id", sa.String(36), nullable=False),
        sa.Column("form_key", sa.String(64), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("category", sa.String(64), nullable=False, server_default="GENERAL"),
        sa.Column("json_schema", _json_type(), nullable=False),
        sa.Column("ui_schema", _json_type(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="DRAFT"),
        sa.Column("created_by", sa.String(36), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("tenant_id", "form_key", "version", name="uq_sys_form_def_tenant_key_ver"),
    )
    op.create_index("ix_sys_form_definitions_tenant_id", "sys_form_definitions", ["tenant_id"])
    op.create_index("ix_sys_form_definitions_root_tenant_id", "sys_form_definitions", ["root_tenant_id"])
    op.create_index("ix_sys_form_definitions_form_key", "sys_form_definitions", ["form_key"])
    op.create_index("ix_sys_form_definitions_status", "sys_form_definitions", ["status"])
    op.create_index("ix_sys_form_def_root_key", "sys_form_definitions", ["root_tenant_id", "form_key"])

    op.create_table(
        "sys_form_records",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "tenant_id",
            sa.String(36),
            sa.ForeignKey("iam_tenants.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("root_tenant_id", sa.String(36), nullable=False),
        sa.Column(
            "form_def_id",
            sa.String(36),
            sa.ForeignKey("sys_form_definitions.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("form_key", sa.String(64), nullable=False),
        sa.Column("form_version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("record_no", sa.String(64), nullable=False, unique=True),
        sa.Column("title", sa.String(255), nullable=False),
        sa.Column("biz_status", sa.String(32), nullable=False, server_default="DRAFT"),
        sa.Column("workflow_inst_id", sa.String(36), nullable=True),
        sa.Column("reporter_id", sa.String(36), nullable=False),
        sa.Column("form_data", _json_type(), nullable=False),
        sa.Column("row_version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_sys_form_records_tenant_id", "sys_form_records", ["tenant_id"])
    op.create_index("ix_sys_form_records_root_tenant_id", "sys_form_records", ["root_tenant_id"])
    op.create_index("ix_sys_form_records_form_def_id", "sys_form_records", ["form_def_id"])
    op.create_index("ix_sys_form_records_form_key", "sys_form_records", ["form_key"])
    op.create_index("ix_sys_form_records_biz_status", "sys_form_records", ["biz_status"])
    op.create_index("ix_sys_form_records_reporter_id", "sys_form_records", ["reporter_id"])
    op.create_index(
        "ix_sys_form_rec_tenant_key", "sys_form_records", ["tenant_id", "form_key", "created_at"]
    )
    op.create_index("ix_sys_form_rec_wf_inst", "sys_form_records", ["workflow_inst_id"])

    op.create_table(
        "wf_definitions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "tenant_id",
            sa.String(36),
            sa.ForeignKey("iam_tenants.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("root_tenant_id", sa.String(36), nullable=False),
        sa.Column("wf_key", sa.String(64), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("form_key", sa.String(64), nullable=True),
        sa.Column("graph_dsl", _json_type(), nullable=False),
        sa.Column("is_published", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("created_by", sa.String(36), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("tenant_id", "wf_key", "version", name="uq_wf_def_tenant_key_ver"),
    )
    op.create_index("ix_wf_definitions_tenant_id", "wf_definitions", ["tenant_id"])
    op.create_index("ix_wf_definitions_root_tenant_id", "wf_definitions", ["root_tenant_id"])
    op.create_index("ix_wf_definitions_wf_key", "wf_definitions", ["wf_key"])
    op.create_index("ix_wf_definitions_form_key", "wf_definitions", ["form_key"])
    op.create_index("ix_wf_definitions_is_published", "wf_definitions", ["is_published"])
    op.create_index("ix_wf_def_root_key", "wf_definitions", ["root_tenant_id", "wf_key"])

    op.create_table(
        "wf_instances",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "tenant_id",
            sa.String(36),
            sa.ForeignKey("iam_tenants.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("root_tenant_id", sa.String(36), nullable=False),
        sa.Column(
            "wf_def_id",
            sa.String(36),
            sa.ForeignKey("wf_definitions.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("wf_key", sa.String(64), nullable=False),
        sa.Column("wf_version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("frozen_graph_dsl", _json_type(), nullable=False),
        sa.Column("biz_type", sa.String(32), nullable=False, server_default="FORM_RECORD"),
        sa.Column("biz_id", sa.String(64), nullable=False),
        sa.Column("title", sa.String(255), nullable=False),
        sa.Column("initiator_id", sa.String(36), nullable=False),
        sa.Column("status", sa.String(24), nullable=False, server_default="RUNNING"),
        sa.Column("current_node_ids", _json_type(), nullable=False),
        sa.Column("variables", _json_type(), nullable=False),
        sa.Column("row_version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("started_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_wf_instances_tenant_id", "wf_instances", ["tenant_id"])
    op.create_index("ix_wf_instances_root_tenant_id", "wf_instances", ["root_tenant_id"])
    op.create_index("ix_wf_instances_wf_def_id", "wf_instances", ["wf_def_id"])
    op.create_index("ix_wf_instances_wf_key", "wf_instances", ["wf_key"])
    op.create_index("ix_wf_instances_initiator_id", "wf_instances", ["initiator_id"])
    op.create_index("ix_wf_instances_status", "wf_instances", ["status"])
    op.create_index("ix_wf_inst_tenant_status", "wf_instances", ["tenant_id", "status", "started_at"])
    op.create_index("ix_wf_inst_biz", "wf_instances", ["biz_type", "biz_id"])

    op.create_table(
        "wf_tasks",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "tenant_id",
            sa.String(36),
            sa.ForeignKey("iam_tenants.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("root_tenant_id", sa.String(36), nullable=False),
        sa.Column(
            "instance_id",
            sa.String(36),
            sa.ForeignKey("wf_instances.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("node_id", sa.String(64), nullable=False),
        sa.Column("node_name", sa.String(128), nullable=False),
        sa.Column("execution_token_id", sa.String(36), nullable=False),
        sa.Column("assignee_id", sa.String(36), nullable=False),
        sa.Column("original_assignee_id", sa.String(36), nullable=True),
        sa.Column("approval_mode", sa.String(16), nullable=False, server_default="OR_SIGN"),
        sa.Column("status", sa.String(24), nullable=False, server_default="PENDING"),
        sa.Column("action_comment", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_wf_tasks_tenant_id", "wf_tasks", ["tenant_id"])
    op.create_index("ix_wf_tasks_root_tenant_id", "wf_tasks", ["root_tenant_id"])
    op.create_index("ix_wf_tasks_instance_id", "wf_tasks", ["instance_id"])
    op.create_index("ix_wf_tasks_assignee_id", "wf_tasks", ["assignee_id"])
    op.create_index("ix_wf_tasks_status", "wf_tasks", ["status"])
    op.create_index("ix_wf_tasks_assignee_status", "wf_tasks", ["assignee_id", "status", "created_at"])
    op.create_index("ix_wf_tasks_instance", "wf_tasks", ["instance_id", "execution_token_id"])


def downgrade() -> None:
    op.drop_table("wf_tasks")
    op.drop_table("wf_instances")
    op.drop_table("wf_definitions")
    op.drop_table("sys_form_records")
    op.drop_table("sys_form_definitions")
