"""Pydantic schemas for Authentication, MFA, Tenant Switching, OIDC, and M2M API Keys."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class LoginRequest(BaseModel):
    username: str
    password: str
    root_tenant_id: str | None = None
    tenant_code: str | None = None
    target_tenant_id: str | None = None
    totp_code: str | None = None


class TokenPairResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "Bearer"
    expires_in: int
    user_id: str
    actor_tenant_id: str
    effective_tenant_id: str
    root_tenant_id: str
    effective_tenant_path: str
    db_shard_key: str
    perm_version: int
    mfa_verified: bool = False
    is_super_admin: bool = False
    username: str = ""
    display_name: str = ""
    tenant_name: str = ""
    tenant_code: str = ""
    signed_internal_context: str


class RefreshRequest(BaseModel):
    refresh_token: str


class LogoutRequest(BaseModel):
    refresh_token: str | None = None
    all_sessions: bool = False


class ChangePasswordRequest(BaseModel):
    old_password: str = Field(..., min_length=1, max_length=128)
    new_password: str = Field(..., min_length=6, max_length=128)


class TenantSwitchRequest(BaseModel):
    target_tenant_id: str


class AccessibleTenantOut(BaseModel):
    tenant_id: str
    code: str
    name: str
    tenant_type: str
    path: str
    db_shard_key: str
    is_home_tenant: bool
    access_via: str


class MFAEnrollResponse(BaseModel):
    user_id: str
    secret: str
    provisioning_uri: str


class MFAVerifyRequest(BaseModel):
    totp_code: str
    refresh_token: str | None = None


class StepUpCheckResponse(BaseModel):
    verified: bool
    mfa_verified_at: datetime | None = None
    reason: str


class OIDCLoginRequest(BaseModel):
    provider: str
    id_token: str
    root_tenant_id: str | None = None
    target_tenant_id: str | None = None


class ApiKeyCreateRequest(BaseModel):
    tenant_id: str
    name: str = Field(..., min_length=1, max_length=200)
    scopes: list[str] = Field(default_factory=list)
    actor_type: str = "IOT"
    service_user_id: str | None = None
    expires_at: datetime | None = None


class ApiKeyCreateResponse(BaseModel):
    id: str
    tenant_id: str
    root_tenant_id: str
    name: str
    key_prefix: str
    raw_api_key: str
    scopes: list[str]
    actor_type: str
    expires_at: datetime | None


class ApiKeyAuthRequest(BaseModel):
    api_key: str


class ApiKeyAuthResponse(BaseModel):
    api_key_id: str
    tenant_id: str
    root_tenant_id: str
    tenant_path: str
    db_shard_key: str
    actor_type: str
    scopes: list[str]
    access_token: str
    signed_internal_context: str
