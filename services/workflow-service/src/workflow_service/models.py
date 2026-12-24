"""ORM models for workflow-service: DAG definitions, instances, flat todos, and logs."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import JSON, Boolean, DateTime, Index, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

PortableJSON = JSON().with_variant(JSONB(), "postgresql")


def new_id() -> str:
    return str(uuid.uuid4())


class WorkflowBase(DeclarativeBase):
    """Dedicated declarative base for workflow-service (decoupled from IAM & Form DBs)."""


class WfDefinition(WorkflowBase):
    """Versioned workflow DAG definition (React Flow compatible)."""

    __tablename__ = "wf_definitions"
    __table_args__ = (
        UniqueConstraint("tenant_id", "wf_key", "version", name="uq_wf2_def_tenant_key_ver"),
        Index("ix_wf2_def_root_key", "root_tenant_id", "wf_key"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    root_tenant_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    wf_key: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    form_key: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    graph_dsl: Mapped[dict[str, Any]] = mapped_column(PortableJSON, nullable=False, default=dict)
    is_published: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class WfInstance(WorkflowBase):
    """Running or completed approval workflow instance with Temporal workflow correlation ID."""

    __tablename__ = "wf_instances"
    __table_args__ = (
        Index("ix_wf2_inst_tenant_status", "tenant_id", "status", "started_at"),
        Index("ix_wf2_inst_biz", "biz_type", "biz_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    temporal_workflow_id: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)
    tenant_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    root_tenant_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    wf_def_id: Mapped[str] = mapped_column(String(36), nullable=False)
    wf_key: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    wf_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    frozen_graph_dsl: Mapped[dict[str, Any]] = mapped_column(PortableJSON, nullable=False, default=dict)
    biz_type: Mapped[str] = mapped_column(String(32), nullable=False, default="FORM_RECORD")
    biz_id: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    initiator_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="RUNNING", index=True)
    current_node_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    variables: Mapped[dict[str, Any]] = mapped_column(PortableJSON, nullable=False, default=dict)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class WfTodoTask(WorkflowBase):
    """Denormalized flat todo/done read-model indexed for sub-10ms queries across 1M+ users."""

    __tablename__ = "wf_todo_tasks"
    __table_args__ = (
        Index("ix_wf2_todo_hot_query", "tenant_id", "assignee_id", "status", "created_at"),
        Index("ix_wf2_todo_inst_node", "instance_id", "node_id"),
        Index("ix_wf2_todo_sla", "status", "sla_due_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(String(36), nullable=False)
    root_tenant_id: Mapped[str] = mapped_column(String(36), nullable=False)
    instance_id: Mapped[str] = mapped_column(String(36), nullable=False)
    biz_type: Mapped[str] = mapped_column(String(32), nullable=False, default="FORM_RECORD")
    biz_id: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    initiator_id: Mapped[str] = mapped_column(String(36), nullable=False)
    node_id: Mapped[str] = mapped_column(String(64), nullable=False)
    node_name: Mapped[str] = mapped_column(String(128), nullable=False)
    assignee_id: Mapped[str] = mapped_column(String(36), nullable=False)
    original_assignee_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    approval_mode: Mapped[str] = mapped_column(String(16), nullable=False, default="OR_SIGN")
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="PENDING")
    action_comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    sla_due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    escalation_assignee_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class WfActionLog(WorkflowBase):
    """Immutable audit trail of every workflow approval, add-sign, transfer, CC, and SLA escalation."""

    __tablename__ = "wf_action_logs"
    __table_args__ = (Index("ix_wf2_log_instance", "instance_id", "created_at"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    instance_id: Mapped[str] = mapped_column(String(36), nullable=False)
    task_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    actor_id: Mapped[str] = mapped_column(String(36), nullable=False)
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
