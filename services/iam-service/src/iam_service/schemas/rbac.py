"""Pydantic schemas for Permissions, Roles, DataScopes, Assignments, and What-If Simulator."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field
from tian_auth_sdk.contracts import DataScopeType, RiskTier

from iam_service.models.rbac import PermType


class PermissionCreate(BaseModel):
    code: str = Field(..., min_length=2, max_length=128)
    service_name: str = Field(..., min_length=1, max_length=64)
    perm_type: PermType = PermType.API
    risk_tier: RiskTier = RiskTier.L0_READ
    package_feature_key: str | None = None
    description: str = ""


class PermissionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    code: str
    service_name: str
    perm_type: str
    risk_tier: str
    package_feature_key: str | None
    description: str


class RoleDataScopeInput(BaseModel):
    module_key: str = "hazard"
    scope_type: DataScopeType = DataScopeType.SELF
    scope_type_label: str = ""
    custom_tenant_ids: list[str] = Field(default_factory=list)
    custom_dept_ids: list[str] = Field(default_factory=list)
    custom_site_ids: list[str] = Field(default_factory=list)
    abac_expr: dict[str, Any] | None = None


class RoleCreate(BaseModel):
    tenant_id: str
    code: str = Field(..., min_length=2, max_length=64)
    name: str = Field(..., min_length=1, max_length=200)
    is_template: bool = False
    is_system: bool = False
    description: str = ""
    permission_codes: list[str] = Field(default_factory=list)
    data_scopes: list[RoleDataScopeInput] = Field(default_factory=list)
    data_scope_labels: list[str] = Field(default_factory=list)
    field_mask_policy: dict[str, Any] = Field(default_factory=dict)
    menu_ids: list[str] = Field(default_factory=list)


class RoleUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = None
    is_template: bool | None = None
    permission_codes: list[str] | None = None
    data_scopes: list[RoleDataScopeInput] | None = None
    field_mask_policy: dict[str, Any] | None = None
    menu_ids: list[str] | None = None


class RoleMenusUpdate(BaseModel):
    menu_ids: list[str] = Field(default_factory=list)


class RoleOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    tenant_id: str
    root_tenant_id: str
    code: str
    name: str
    is_template: bool
    source_template_id: str | None
    field_mask_policy: dict[str, Any]
    is_system: bool
    description: str
    permission_codes: list[str] = Field(default_factory=list)
    menu_ids: list[str] = Field(default_factory=list)
    data_scopes: list[RoleDataScopeInput] = Field(default_factory=list)
    data_scope_labels: list[str] = Field(default_factory=list)


class UserRoleAssignRequest(BaseModel):
    user_id: str
    role_id: str
    tenant_id: str
    granted_scope_path: str | None = None
    expires_at: datetime | None = None
    grantor_user_id: str | None = None
    enforce_anti_escalation: bool = True


class UserRoleOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    user_id: str
    role_id: str
    tenant_id: str
    granted_scope_path: str
    expires_at: datetime | None
    granted_by: str | None
    created_at: datetime


class SimulatePermissionRequest(BaseModel):
    user_id: str
    target_tenant_id: str
    perm_code: str
    module_key: str = "hazard"
    resource_attrs: dict[str, Any] = Field(default_factory=dict)
    required_cert_key: str | None = None


class SimulationStep(BaseModel):
    step: str
    passed: bool
    detail: str


class SimulatePermissionResponse(BaseModel):
    allowed: bool
    user_id: str
    target_tenant_id: str
    perm_code: str
    decision_reason: str
    decision_chain: list[SimulationStep]
    effective_perm_version: int
    matched_data_scope: dict[str, Any] | None = None
    applied_field_policy: dict[str, str] = Field(default_factory=dict)
