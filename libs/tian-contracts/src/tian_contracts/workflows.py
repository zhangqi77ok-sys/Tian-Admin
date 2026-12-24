"""Cross-service Approval Workflow & ReBAC collaboration contracts."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class WorkflowFinishedPayload(BaseModel):
    """Event payload emitted when a workflow instance completes (APPROVED/REJECTED/CANCELLED)."""

    model_config = ConfigDict(frozen=True)

    instance_id: str
    tenant_id: str
    root_tenant_id: str
    wf_key: str
    biz_type: str
    biz_id: str
    final_status: str  # APPROVED | REJECTED | CANCELLED
    variables: dict[str, Any] = Field(default_factory=dict)


class RebacRelationTuple(BaseModel):
    """Google Zanzibar / OpenFGA relation tuple for dynamic document & workflow permissions."""

    model_config = ConfigDict(frozen=True)

    tenant_id: str
    subject: str  # e.g. "user:u_123"
    relation: str  # e.g. "approver" | "viewer" | "cc" | "editor"
    object_ref: str  # e.g. "form_record:rec_001" | "wf_instance:wf_001"
