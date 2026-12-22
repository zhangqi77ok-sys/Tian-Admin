"""Pydantic schemas for tamper-evident Audit Log queries and chain verification."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict


class AuditLogOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    seq_no: int
    tenant_id: str
    root_tenant_id: str
    actor_id: str
    actor_type: str
    actor_type_label: str = ""
    action: str
    action_label: str = ""
    resource_type: str
    resource_id: str
    is_cross_tenant: bool
    target_tenant_id: str | None
    trace_id: str | None
    before_snapshot: dict[str, Any] | None
    after_snapshot: dict[str, Any] | None
    prev_hash: str
    entry_hash: str
    created_at: datetime


class AuditChainVerifyResponse(BaseModel):
    tenant_id: str
    valid: bool
    checked_entries: int
    broken_at_seq: int | None = None
    broken_entry_id: str | None = None
    detail: str
