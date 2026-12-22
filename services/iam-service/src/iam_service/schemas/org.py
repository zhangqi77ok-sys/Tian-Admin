"""Pydantic schemas for Department tree, Safety Site Grid tree, and Users."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from iam_service.models.org import RiskGrade
from iam_service.models.user import UserStatus, UserType


class DepartmentCreate(BaseModel):
    tenant_id: str
    code: str = Field(..., min_length=1, max_length=64)
    name: str = Field(..., min_length=1, max_length=200)
    parent_id: str | None = None


class DepartmentUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    code: str | None = Field(default=None, min_length=1, max_length=64)
    parent_id: str | None = None
    status: str | None = None


class DepartmentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    tenant_id: str
    root_tenant_id: str
    code: str
    name: str
    parent_id: str | None
    dept_path: str
    depth: int
    status: str
    created_at: datetime


class SiteGridCreate(BaseModel):
    tenant_id: str
    code: str = Field(..., min_length=1, max_length=64)
    name: str = Field(..., min_length=1, max_length=200)
    parent_id: str | None = None
    risk_grade: RiskGrade = RiskGrade.LOW
    geo_fence: dict[str, Any] | None = None


class SiteGridUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    code: str | None = Field(default=None, min_length=1, max_length=64)
    parent_id: str | None = None
    risk_grade: RiskGrade | None = None
    geo_fence: dict[str, Any] | None = None
    status: str | None = None


class SiteGridOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    tenant_id: str
    root_tenant_id: str
    code: str
    name: str
    parent_id: str | None
    site_path: str
    depth: int
    risk_grade: str
    geo_fence: dict[str, Any] | None
    status: str
    created_at: datetime


class UserCreate(BaseModel):
    tenant_id: str
    username: str = Field(..., min_length=2, max_length=128)
    display_name: str = Field(..., min_length=1, max_length=200)
    password: str | None = None
    email: str | None = None
    phone: str | None = None
    dept_id: str | None = None
    extra_dept_ids: list[str] = Field(default_factory=list)
    site_ids: list[str] = Field(default_factory=list)
    user_type: UserType = UserType.INTERNAL
    contractor_valid_until: datetime | None = None
    safety_exam_passed: bool = False
    abac_certs: dict[str, Any] = Field(default_factory=dict)
    oidc_provider: str | None = None
    oidc_sub: str | None = None
    is_super_admin: bool = False
    position_ids: list[str] = Field(default_factory=list)


class UserUpdate(BaseModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=200)
    tenant_id: str | None = None
    dept_id: str | None = None
    user_type: UserType | None = None
    status: UserStatus | None = None
    is_super_admin: bool | None = None
    position_ids: list[str] | None = None


class UserResetPasswordRequest(BaseModel):
    new_password: str = Field(..., min_length=6, max_length=128)


class UserRolesUpdate(BaseModel):
    role_ids: list[str] = Field(default_factory=list)
    tenant_id: str | None = None
    grantor_user_id: str | None = None
    enforce_anti_escalation: bool = False


class UserCertUpdate(BaseModel):
    abac_certs: dict[str, Any]
    merge: bool = True


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    tenant_id: str
    root_tenant_id: str
    dept_id: str | None
    extra_dept_ids: list[str]
    site_ids: list[str]
    username: str
    display_name: str
    is_super_admin: bool = False
    user_type: str
    user_type_label: str = ""
    contractor_valid_until: datetime | None
    safety_exam_passed: bool
    mfa_enabled: bool
    abac_certs: dict[str, Any]
    status: UserStatus | str
    status_label: str = ""
    position_ids: list[str] = Field(default_factory=list)
    position_names: list[str] = Field(default_factory=list)
    role_ids: list[str] = Field(default_factory=list)
    role_names: list[str] = Field(default_factory=list)
    created_at: datetime
