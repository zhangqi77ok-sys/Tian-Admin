"""Pydantic schemas for SoD rules, Delegations, and One-click Offboarding."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from iam_service.models.governance import DelegationStatus, EnforcementMode, SoDRuleType


class SoDRuleCreate(BaseModel):
    root_tenant_id: str
    code: str = Field(..., min_length=2, max_length=64)
    name: str = Field(..., min_length=1, max_length=200)
    rule_type: SoDRuleType
    conflict_items: list[str] = Field(..., min_length=2)
    enforcement_mode: EnforcementMode = EnforcementMode.BLOCK


class SoDRuleOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    root_tenant_id: str
    code: str
    name: str
    rule_type: str
    conflict_items: list[str]
    enforcement_mode: str
    is_active: bool
    created_at: datetime


class DelegationCreate(BaseModel):
    tenant_id: str
    delegator_id: str
    delegatee_id: str
    scope_modules: list[str] = Field(default_factory=lambda: ["*"])
    required_cert_keys: list[str] = Field(default_factory=list)
    require_same_cert: bool = True
    valid_from: datetime
    valid_until: datetime
    reason: str = ""


class DelegationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    root_tenant_id: str
    tenant_id: str
    delegator_id: str
    delegatee_id: str
    scope_modules: list[str]
    required_cert_keys: list[str]
    require_same_cert: bool
    valid_from: datetime
    valid_until: datetime
    status: DelegationStatus | str
    reason: str
    created_at: datetime


class OffboardRequest(BaseModel):
    reason: str = "Employee offboarded"
    handoff_user_id: str | None = None
    actor_id: str | None = None


class OffboardResponse(BaseModel):
    user_id: str
    root_tenant_id: str
    status: str
    revoked_sessions: int
    revoked_delegations: int
    new_perm_version: int
    event_id: str
