"""Authentication, Multi-tenant switch, Refresh rotation, MFA, OIDC SSO, and API Key endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession
from tian_auth_sdk.context import TenantContext

from iam_service.api.deps import (
    IAMContainer,
    get_actor_id,
    get_container,
    get_optional_actor_ctx,
    get_session,
    require_actor_ctx,
)
from iam_service.exceptions import ValidationError
from iam_service.schemas.auth import (
    AccessibleTenantOut,
    ApiKeyAuthRequest,
    ApiKeyAuthResponse,
    ApiKeyCreateRequest,
    ApiKeyCreateResponse,
    ChangePasswordRequest,
    LoginRequest,
    LogoutRequest,
    MFAEnrollResponse,
    MFAVerifyRequest,
    OIDCLoginRequest,
    RefreshRequest,
    StepUpCheckResponse,
    TenantSwitchRequest,
    TokenPairResponse,
)

router = APIRouter(prefix="/api/v1/auth", tags=["authentication"])


@router.post("/login", response_model=TokenPairResponse)
async def login(
    payload: LoginRequest,
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> TokenPairResponse:
    return await container.auth_service.login(session, payload)


@router.post("/refresh", response_model=TokenPairResponse)
async def refresh_tokens(
    payload: RefreshRequest,
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> TokenPairResponse:
    return await container.auth_service.refresh_tokens(session, payload)


@router.post("/logout")
async def logout(
    payload: LogoutRequest,
    request: Request,
    ctx: TenantContext | None = Depends(get_optional_actor_ctx),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> dict[str, int]:
    revoked = await container.auth_service.revoke_sessions(
        session,
        user_id=ctx.user_id if ctx else None,
        refresh_token=payload.refresh_token,
        all_sessions=payload.all_sessions,
    )
    auth_hdr = request.headers.get("Authorization", "")
    if auth_hdr.lower().startswith("bearer "):
        try:
            import jwt as _pyjwt
            from tian_auth_sdk.revocation import get_revocation_store

            unverified = _pyjwt.decode(auth_hdr[7:].strip(), options={"verify_signature": False})
            jti = unverified.get("jti")
            if jti:
                await get_revocation_store().revoke_jti(str(jti), ttl_seconds=86400)
        except Exception:
            pass
    return {"revoked_sessions": revoked}


@router.post("/change-password")
async def change_password(
    payload: ChangePasswordRequest,
    ctx: TenantContext = Depends(require_actor_ctx),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> dict[str, str]:
    return await container.auth_service.change_password(
        session, ctx.user_id, payload.old_password, payload.new_password
    )


@router.post("/kick-out/{user_id}")
async def kick_out_user(
    user_id: str,
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
    actor_id: str = Depends(get_actor_id),
) -> dict[str, int]:
    revoked = await container.auth_service.revoke_sessions(
        session,
        user_id=user_id,
        all_sessions=True,
        bump_perm_version=True,
        actor_id=actor_id,
    )
    return {"revoked_sessions": revoked}


@router.get("/tenants", response_model=list[AccessibleTenantOut])
async def discover_accessible_tenants(
    user_id: str | None = Query(default=None),
    ctx: TenantContext | None = Depends(get_optional_actor_ctx),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> list[AccessibleTenantOut]:
    resolved_user_id = user_id or (ctx.user_id if ctx else None)
    if not resolved_user_id:
        raise ValidationError("Provide user_id query parameter or Bearer token.")
    return await container.auth_service.discover_accessible_tenants(session, resolved_user_id)


@router.post("/switch-tenant", response_model=TokenPairResponse)
async def switch_tenant(
    payload: TenantSwitchRequest,
    ctx: TenantContext = Depends(require_actor_ctx),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> TokenPairResponse:
    return await container.auth_service.switch_tenant(
        session, ctx.user_id, payload.target_tenant_id
    )


@router.post("/mfa/enroll/{user_id}", response_model=MFAEnrollResponse)
async def enroll_mfa(
    user_id: str,
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> MFAEnrollResponse:
    return await container.auth_service.enroll_mfa(session, user_id)


@router.post("/mfa/verify/{user_id}", response_model=StepUpCheckResponse)
async def verify_mfa_step_up(
    user_id: str,
    payload: MFAVerifyRequest,
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> StepUpCheckResponse:
    return await container.auth_service.verify_mfa_step_up(
        session,
        user_id,
        payload.totp_code,
        refresh_token=payload.refresh_token,
    )


@router.get("/mfa/step-up/{user_id}", response_model=StepUpCheckResponse)
async def check_mfa_step_up(
    user_id: str,
    refresh_token: str | None = Query(default=None),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> StepUpCheckResponse:
    return await container.auth_service.check_step_up_status(
        session, user_id, refresh_token=refresh_token
    )


@router.post("/oidc/login", response_model=TokenPairResponse)
async def oidc_login(
    payload: OIDCLoginRequest,
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> TokenPairResponse:
    return await container.auth_service.login_with_oidc(session, payload)


@router.post("/api-keys", response_model=ApiKeyCreateResponse, status_code=201)
async def create_api_key(
    payload: ApiKeyCreateRequest,
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
    actor_id: str = Depends(get_actor_id),
) -> ApiKeyCreateResponse:
    return await container.auth_service.create_api_key(session, payload, actor_id=actor_id)


@router.post("/api-keys/authenticate", response_model=ApiKeyAuthResponse)
async def authenticate_api_key(
    payload: ApiKeyAuthRequest,
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> ApiKeyAuthResponse:
    return await container.auth_service.authenticate_api_key(session, payload.api_key)


@router.delete("/api-keys/{api_key_id}")
async def revoke_api_key(
    api_key_id: str,
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
    actor_id: str = Depends(get_actor_id),
) -> dict[str, str]:
    api_key = await container.auth_service.revoke_api_key(
        session, api_key_id, actor_id=actor_id
    )
    return {"id": api_key.id, "status": "REVOKED"}
