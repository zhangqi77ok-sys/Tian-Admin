"""Authentication, Multi-tenant switch, Refresh rotation, MFA, OIDC SSO, and API Key endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession
from tian_auth_sdk.context import TenantContext

from iam_service.api.deps import (
    IAMContainer,
    ensure_permission,
    ensure_same_root,
    get_actor_id,
    get_container,
    get_optional_actor_ctx,
    get_session,
    is_platform_superadmin,
    require_actor_ctx,
    require_permission,
    service_auth_required,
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
    ctx: TenantContext | None = Depends(
        require_permission("iam:user:manage", "iam:governance:manage")
    ),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
    actor_id: str = Depends(get_actor_id),
) -> dict[str, int]:
    if ctx is not None and not is_platform_superadmin(ctx):
        target = await container.org_service.get_user(session, user_id)
        ensure_same_root(ctx, target.root_tenant_id, detail="禁止踢下线其他集团用户")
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
    # 可访问租户清单只能查本人；查他人须平台超管或本集团用户管理员
    if ctx is not None and resolved_user_id != ctx.user_id and not is_platform_superadmin(ctx):
        await ensure_permission(container, session, ctx, "iam:user:manage")
        target = await container.org_service.get_user(session, resolved_user_id)
        ensure_same_root(ctx, target.root_tenant_id, detail="禁止查看其他集团用户的可访问租户")
    elif ctx is None and service_auth_required():
        raise HTTPException(status_code=401, detail="Authentication required.")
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
    ctx: TenantContext | None = Depends(get_optional_actor_ctx),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> MFAEnrollResponse:
    # Enrolling returns the TOTP secret: only the account owner, the platform
    # super admin, or a user-manager in the same root tenant may do it.
    if ctx is None:
        if service_auth_required():
            raise HTTPException(status_code=401, detail="Authentication required.")
    elif ctx.user_id != user_id and not is_platform_superadmin(ctx):
        await ensure_permission(container, session, ctx, "iam:user:manage")
        target = await container.org_service.get_user(session, user_id)
        ensure_same_root(ctx, target.root_tenant_id, detail="禁止为其他集团用户重置 MFA")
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
    ctx: TenantContext | None = Depends(
        require_permission("iam:user:manage", "iam:governance:manage")
    ),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
    actor_id: str = Depends(get_actor_id),
) -> ApiKeyCreateResponse:
    if ctx is not None and not is_platform_superadmin(ctx):
        tenant = await container.tenant_service.get_tenant(session, payload.tenant_id)
        ensure_same_root(ctx, tenant.root_tenant_id, detail="禁止为其他集团铸造 API Key")
        if payload.service_user_id:
            service_user = await container.org_service.get_user(
                session, payload.service_user_id
            )
            ensure_same_root(
                ctx, service_user.root_tenant_id, detail="服务账号不属于本集团"
            )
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
    ctx: TenantContext | None = Depends(
        require_permission("iam:user:manage", "iam:governance:manage")
    ),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
    actor_id: str = Depends(get_actor_id),
) -> dict[str, str]:
    if ctx is not None and not is_platform_superadmin(ctx):
        existing = await container.auth_service.get_api_key(session, api_key_id)
        ensure_same_root(ctx, existing.root_tenant_id, detail="禁止吊销其他集团 API Key")
    api_key = await container.auth_service.revoke_api_key(
        session, api_key_id, actor_id=actor_id
    )
    return {"id": api_key.id, "status": "REVOKED"}
