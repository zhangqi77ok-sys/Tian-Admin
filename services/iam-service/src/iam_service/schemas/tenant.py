"""Pydantic schemas for tenant lifecycle and SaaS packaging."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from iam_service.models.tenant import IsolationMode, TenantStatus, TenantType


class TenantCreate(BaseModel):
    code: str = Field(..., min_length=2, max_length=64)
    name: str = Field(..., min_length=1, max_length=200)
    tenant_type: TenantType = TenantType.GROUP
    parent_id: str | None = None
    tenant_no: int | None = None
    is_platform: bool = False
    isolation_mode: IsolationMode = IsolationMode.SHARED_ROW
    db_shard_key: str | None = None
    schema_name: str | None = None
    vector_namespace: str | None = None
    feature_flags: list[str] | dict[str, bool] = Field(default_factory=list)
    allow_group_drilldown: bool = True
    quotas: dict[str, Any] = Field(default_factory=dict)


class TenantFeatureFlagsUpdate(BaseModel):
    feature_flags: list[str] | dict[str, bool]
    propagate_to_descendants: bool = False


class RoleTemplatePushRequest(BaseModel):
    template_role_id: str
    target_tenant_ids: list[str] | None = None
    overwrite_existing: bool = True


class TenantMenusUpdate(BaseModel):
    menu_ids: list[str] = Field(default_factory=list)


class TenantOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    tenant_no: int | None = None
    is_platform: bool = False
    code: str
    name: str
    tenant_type: str
    tenant_type_label: str = ""
    parent_id: str | None
    root_tenant_id: str
    path: str
    depth: int
    isolation_mode: str
    isolation_mode_label: str = ""
    db_shard_key: str
    schema_name: str | None
    vector_namespace: str | None
    feature_flags: list[str]
    menu_count: int = 0
    allow_group_drilldown: bool
    status: TenantStatus | str
    status_label: str = ""
    quotas: dict[str, Any]
    created_at: datetime
    updated_at: datetime


class DrilldownCheckResponse(BaseModel):
    allowed: bool
    reason: str
    actor_scope_path: str
    target_tenant_id: str
    target_path: str
