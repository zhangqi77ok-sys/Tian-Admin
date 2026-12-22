"""Workflow engine ORM models (version-frozen DAG definitions, instances, and tasks)."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from iam_service.models.base import IAMBase, PortableJSON, new_id


class WfDefinition(IAMBase):
    """Versioned workflow DAG definition edited with React Flow (@xyflow/react)."""

    __tablename__ = "wf_definitions"
    __table_args__ = (
        UniqueConstraint("tenant_id", "wf_key", "version", name="uq_wf_def_tenant_key_ver"),
        Index("ix_wf_def_root_key", "root_tenant_id", "wf_key"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("iam_tenants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    root_tenant_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    wf_key: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    form_key: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    graph_dsl: Mapped[dict] = mapped_column(PortableJSON, nullable=False, default=dict)
    is_published: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, index=True)
    created_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class WfInstance(IAMBase):
    """Running or finished workflow instance with immutable frozen_graph_dsl snapshot."""

    __tablename__ = "wf_instances"
    __table_args__ = (
        Index("ix_wf_inst_tenant_status", "tenant_id", "status", "started_at"),
        Index("ix_wf_inst_biz", "biz_type", "biz_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("iam_tenants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    root_tenant_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    wf_def_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("wf_definitions.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    wf_key: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    wf_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    frozen_graph_dsl: Mapped[dict] = mapped_column(PortableJSON, nullable=False, default=dict)
    biz_type: Mapped[str] = mapped_column(String(32), nullable=False, default="FORM_RECORD")
    biz_id: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    initiator_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="RUNNING", index=True)
    current_node_ids: Mapped[list] = mapped_column(PortableJSON, nullable=False, default=list)
    variables: Mapped[dict] = mapped_column(PortableJSON, nullable=False, default=dict)
    row_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class WfTask(IAMBase):
    """Approval/CC task assigned to a user for a specific workflow node execution token."""

    __tablename__ = "wf_tasks"
    __table_args__ = (
        Index("ix_wf_tasks_assignee_status", "assignee_id", "status", "created_at"),
        Index("ix_wf_tasks_instance", "instance_id", "execution_token_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("iam_tenants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    root_tenant_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    instance_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("wf_instances.id", ondelete="CASCADE"), nullable=False, index=True
    )
    node_id: Mapped[str] = mapped_column(String(64), nullable=False)
    node_name: Mapped[str] = mapped_column(String(128), nullable=False)
    execution_token_id: Mapped[str] = mapped_column(String(36), nullable=False)
    assignee_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    original_assignee_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    approval_mode: Mapped[str] = mapped_column(String(16), nullable=False, default="OR_SIGN")
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="PENDING", index=True)
    action_comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
