"""Authentication, Multi-Tenant Switching, Refresh Rotation, TOTP MFA, Contractor Guard, OIDC & API Keys."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Protocol, runtime_checkable

import jwt
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession
from tian_auth_sdk.context import ActorType, TenantContext
from tian_auth_sdk.sharding import generate_uuid7
from tian_auth_sdk.telemetry import (
    SpanKind,
    TraceExporter,
    get_current_trace_id,
    start_span,
)
from tian_auth_sdk.token import (
    TokenConfig,
    blind_index_hmac,
    create_access_token,
    decrypt_field,
    encrypt_field,
    sign_internal_context,
    verify_access_token,
)

from iam_service.config import IAMSettings
from iam_service.exceptions import (
    AuthenticationError,
    ContractorAccessDeniedError,
    CrossTenantAccessError,
    ForbiddenError,
    MFARequiredError,
    NotFoundError,
    ValidationError,
)
from iam_service.models.governance import Delegation, DelegationStatus
from iam_service.models.rbac import UserRole
from iam_service.models.tenant import Tenant, TenantStatus
from iam_service.models.user import ApiKey, RefreshSession, User, UserStatus, UserType
from iam_service.schemas.auth import (
    AccessibleTenantOut,
    ApiKeyAuthResponse,
    ApiKeyCreateRequest,
    ApiKeyCreateResponse,
    LoginRequest,
    MFAEnrollResponse,
    OIDCLoginRequest,
    RefreshRequest,
    StepUpCheckResponse,
    TokenPairResponse,
)
from iam_service.security import (
    build_totp_provisioning_uri,
    ensure_utc,
    generate_opaque_token,
    generate_totp_secret,
    hash_password,
    hash_token,
    is_path_within,
    utc_now,
    verify_password,
    verify_totp_code,
)
from iam_service.services.audit_service import AuditService
from iam_service.services.org_service import OrgService
from iam_service.services.rbac_compiler import RBACCompilerService
from iam_service.services.tenant_service import TenantService


@dataclass(frozen=True)
class OIDCClaims:
    """Normalized identity claims extracted from an external OIDC provider ID token."""

    provider: str
    sub: str
    email: str | None = None
    preferred_username: str | None = None


@runtime_checkable
class OIDCProviderVerifier(Protocol):
    """Protocol for verifying ID tokens from enterprise OIDC IdPs (Azure AD, Okta, Keycloak, etc.)."""

    def verify_id_token(self, id_token: str) -> OIDCClaims: ...


class StaticJWTOIDCVerifier:
    """Built-in JWT-based OIDC provider verifier (HS256/RS256) for enterprise IdP integration & tests."""

    def __init__(
        self,
        provider_name: str,
        *,
        secret_or_public_key: str,
        algorithms: list[str] | None = None,
        issuer: str | None = None,
        audience: str | None = None,
    ) -> None:
        self.provider_name = provider_name
        self.secret_or_public_key = secret_or_public_key
        self.algorithms = algorithms or ["HS256"]
        self.issuer = issuer
        self.audience = audience

    def verify_id_token(self, id_token: str) -> OIDCClaims:
        try:
            claims = jwt.decode(
                id_token,
                self.secret_or_public_key,
                algorithms=self.algorithms,
                issuer=self.issuer,
                audience=self.audience,
                options={"verify_aud": bool(self.audience)},
            )
        except jwt.PyJWTError as exc:
            raise AuthenticationError(f"Invalid OIDC ID token: {exc}") from exc

        sub = claims.get("sub")
        if not sub:
            raise AuthenticationError("OIDC ID token missing 'sub' claim.")
        return OIDCClaims(
            provider=self.provider_name,
            sub=str(sub),
            email=claims.get("email"),
            preferred_username=claims.get("preferred_username"),
        )


class OIDCProviderRegistry:
    """Registry of configured external OIDC Identity Providers."""

    def __init__(self) -> None:
        self._providers: dict[str, OIDCProviderVerifier] = {}

    def register(self, name: str, verifier: OIDCProviderVerifier) -> None:
        self._providers[name] = verifier

    def get(self, name: str) -> OIDCProviderVerifier:
        verifier = self._providers.get(name)
        if verifier is None:
            raise ValidationError(f"OIDC provider '{name}' is not configured.")
        return verifier


class AuthService:
    """Password/OIDC/API-key auth, tenant switching, refresh rotation, MFA, and kick-out."""

    def __init__(
        self,
        settings: IAMSettings,
        tenant_service: TenantService,
        org_service: OrgService,
        rbac_compiler: RBACCompilerService,
        audit_service: AuditService,
        oidc_registry: OIDCProviderRegistry | None = None,
        trace_exporter: TraceExporter | None = None,
    ) -> None:
        self.settings = settings
        self.tenants = tenant_service
        self.org = org_service
        self.rbac = rbac_compiler
        self.audit = audit_service
        self.oidc_registry = oidc_registry or OIDCProviderRegistry()
        self.trace_exporter = trace_exporter
        self.token_config = TokenConfig(
            secret_key=settings.jwt_secret,
            algorithm=settings.jwt_algorithm,
            access_token_ttl_seconds=settings.access_token_ttl_seconds,
            refresh_token_ttl_seconds=settings.refresh_token_ttl_seconds,
            issuer=settings.jwt_issuer,
        )

    def _assert_user_can_authenticate(self, user: User, *, now: datetime) -> None:
        """Enforce active status and External Contractor safety exam + validity window."""
        if user.status != UserStatus.ACTIVE.value:
            raise AuthenticationError(f"User account is disabled/offboarded (status={user.status}).")

        if user.user_type == UserType.CONTRACTOR.value:
            if not user.safety_exam_passed:
                raise ContractorAccessDeniedError(
                    "External contractor login blocked: safety_exam_passed is False."
                )
            valid_until = ensure_utc(user.contractor_valid_until)
            if valid_until is None or valid_until <= now:
                raise ContractorAccessDeniedError(
                    "External contractor login blocked: contractor_valid_until is missing or expired."
                )

    async def _issue_token_pair(
        self,
        session: AsyncSession,
        *,
        user: User,
        effective_tenant: Tenant,
        now: datetime,
        family_id: str | None = None,
        mfa_verified_at: datetime | None = None,
        allow_subtree_read: bool = False,
    ) -> TokenPairResponse:
        perm_version = await self.rbac.get_perm_version(
            session, user.id, effective_tenant.root_tenant_id
        )
        trace_id = get_current_trace_id() or generate_uuid7()

        ctx = TenantContext(
            user_id=user.id,
            actor_tenant_id=user.tenant_id,
            effective_tenant_id=effective_tenant.id,
            root_tenant_id=effective_tenant.root_tenant_id,
            effective_tenant_path=effective_tenant.path,
            db_shard_key=effective_tenant.db_shard_key,
            perm_version=perm_version,
            trace_id=trace_id,
            actor_type=ActorType.HUMAN,
            allow_subtree_read=allow_subtree_read,
        )

        access_token = create_access_token(
            ctx,
            self.token_config,
            extra_claims={"mfa_verified": mfa_verified_at is not None},
        )
        signed_ctx = sign_internal_context(ctx, self.settings.internal_context_secret)

        raw_refresh = generate_opaque_token("rt_")
        refresh_session = RefreshSession(
            user_id=user.id,
            root_tenant_id=effective_tenant.root_tenant_id,
            effective_tenant_id=effective_tenant.id,
            token_hash=hash_token(raw_refresh),
            family_id=family_id or generate_uuid7(),
            is_revoked=False,
            expires_at=now + timedelta(seconds=self.settings.refresh_token_ttl_seconds),
            mfa_verified_at=mfa_verified_at,
        )
        session.add(refresh_session)
        await session.flush()

        return TokenPairResponse(
            access_token=access_token,
            refresh_token=raw_refresh,
            expires_in=self.settings.access_token_ttl_seconds,
            user_id=user.id,
            actor_tenant_id=user.tenant_id,
            effective_tenant_id=effective_tenant.id,
            root_tenant_id=effective_tenant.root_tenant_id,
            effective_tenant_path=effective_tenant.path,
            db_shard_key=effective_tenant.db_shard_key,
            perm_version=perm_version,
            mfa_verified=mfa_verified_at is not None,
            is_super_admin=user.is_super_admin,
            username=user.username,
            display_name=user.display_name,
            tenant_name=effective_tenant.name,
            tenant_code=effective_tenant.code,
            signed_internal_context=signed_ctx,
        )

    def verify_bearer_token(self, token: str) -> TenantContext:
        """Verify an access token issued by iam-service and reconstruct TenantContext."""
        try:
            claims = verify_access_token(token, self.token_config)
            return TenantContext.model_validate(claims)
        except Exception as exc:
            raise AuthenticationError(f"Invalid or expired access token: {exc}") from exc

    # ---- Password Login ----

    async def login(
        self,
        session: AsyncSession,
        req: LoginRequest,
        *,
        now: datetime | None = None,
    ) -> TokenPairResponse:
        ref_time = ensure_utc(now) or utc_now()

        # Look up by globally unique username (no tenant_code required)
        user = (
            await session.execute(select(User).where(User.username == req.username))
        ).scalar_one_or_none()
        if user is None:
            raise AuthenticationError("Invalid username or password.")

        # Optional backward-compatible tenant validation when explicitly passed
        if req.root_tenant_id and user.root_tenant_id != req.root_tenant_id:
            raise AuthenticationError("Invalid username or password.")
        if req.tenant_code:
            tenant = await self.tenants.get_tenant_by_code(session, req.tenant_code)
            if not user.is_super_admin and user.root_tenant_id != tenant.root_tenant_id:
                raise AuthenticationError("Invalid username or password.")

        if not verify_password(req.password, user.password_hash):
            raise AuthenticationError("Invalid username or password.")

        self._assert_user_can_authenticate(user, now=ref_time)

        # TOTP MFA Verification
        mfa_verified_at: datetime | None = None
        if user.mfa_enabled:
            if not req.totp_code:
                raise MFARequiredError("TOTP MFA code is required for this user.")
            if not user.mfa_secret_enc:
                raise AuthenticationError("MFA enabled but secret is missing.")
            secret = decrypt_field(user.mfa_secret_enc, self.settings.get_encryption_key_bytes())
            if not verify_totp_code(secret, req.totp_code):
                raise MFARequiredError("Invalid TOTP MFA code.")
            mfa_verified_at = ref_time

        # Determine effective tenant
        if req.target_tenant_id and req.target_tenant_id != user.tenant_id:
            effective_tenant = await self._validate_tenant_access(
                session, user, req.target_tenant_id, now=ref_time
            )
        else:
            effective_tenant = await self.tenants.get_tenant(session, user.tenant_id)

        pair = await self._issue_token_pair(
            session,
            user=user,
            effective_tenant=effective_tenant,
            now=ref_time,
            mfa_verified_at=mfa_verified_at,
        )

        await self.audit.append_log(
            session,
            tenant_id=effective_tenant.id,
            root_tenant_id=effective_tenant.root_tenant_id,
            actor_id=user.id,
            action="auth.login",
            resource_type="session",
            resource_id=user.id,
            is_cross_tenant=(effective_tenant.id != user.tenant_id),
            target_tenant_id=effective_tenant.id,
            after_snapshot={"username": user.username, "mfa_verified": pair.mfa_verified},
        )
        return pair

    # ---- Multi-Tenant Discovery & Tenant Switching ----

    async def discover_accessible_tenants(
        self,
        session: AsyncSession,
        user_id: str,
        *,
        now: datetime | None = None,
    ) -> list[AccessibleTenantOut]:
        """Discover all tenants a user is permitted to access within their root_tenant_id."""
        ref_time = ensure_utc(now) or utc_now()
        user = await self.org.get_user(session, user_id)
        if user.status != UserStatus.ACTIVE.value:
            return []

        if user.is_super_admin:
            all_tenants = list(
                (
                    await session.execute(
                        select(Tenant)
                        .where(Tenant.status == TenantStatus.ACTIVE.value)
                        .order_by(Tenant.depth.asc(), Tenant.path.asc())
                    )
                )
                .scalars()
                .all()
            )
            return [
                AccessibleTenantOut(
                    tenant_id=t.id,
                    code=t.code,
                    name=t.name,
                    tenant_type=t.tenant_type,
                    path=t.path,
                    db_shard_key=t.db_shard_key,
                    is_home_tenant=(t.id == user.tenant_id),
                    access_via="HOME_TENANT" if t.id == user.tenant_id else "SUPER_ADMIN",
                )
                for t in all_tenants
            ]

        all_res = await session.execute(
            select(Tenant)
            .where(
                Tenant.root_tenant_id == user.root_tenant_id,
                Tenant.status == TenantStatus.ACTIVE.value,
            )
            .order_by(Tenant.depth.asc(), Tenant.path.asc())
        )
        group_tenants = list(all_res.scalars().all())
        tenants_by_id = {t.id: t for t in group_tenants}

        # Active user roles
        ur_res = await session.execute(
            select(UserRole).where(UserRole.user_id == user.id)
        )
        active_role_paths: list[str] = []
        for ur in ur_res.scalars().all():
            exp = ensure_utc(ur.expires_at)
            if exp is not None and exp <= ref_time:
                continue
            active_role_paths.append(ur.granted_scope_path)

        # Active delegations
        del_res = await session.execute(
            select(Delegation).where(
                Delegation.delegatee_id == user.id,
                Delegation.root_tenant_id == user.root_tenant_id,
                Delegation.status == DelegationStatus.ACTIVE.value,
            )
        )
        delegation_paths: list[str] = []
        for d in del_res.scalars().all():
            v_from = ensure_utc(d.valid_from)
            v_until = ensure_utc(d.valid_until)
            if v_from and v_until and v_from <= ref_time <= v_until:
                dt = tenants_by_id.get(d.tenant_id)
                if dt is not None:
                    delegation_paths.append(dt.path)

        accessible: list[AccessibleTenantOut] = []
        for t in group_tenants:
            if t.id == user.tenant_id:
                accessible.append(
                    AccessibleTenantOut(
                        tenant_id=t.id,
                        code=t.code,
                        name=t.name,
                        tenant_type=t.tenant_type,
                        path=t.path,
                        db_shard_key=t.db_shard_key,
                        is_home_tenant=True,
                        access_via="HOME_TENANT",
                    )
                )
                continue

            matched_role = any(
                is_path_within(t.path, rp) and (t.path == rp or t.allow_group_drilldown)
                for rp in active_role_paths
            )
            if matched_role:
                accessible.append(
                    AccessibleTenantOut(
                        tenant_id=t.id,
                        code=t.code,
                        name=t.name,
                        tenant_type=t.tenant_type,
                        path=t.path,
                        db_shard_key=t.db_shard_key,
                        is_home_tenant=False,
                        access_via="ROLE_SUBTREE",
                    )
                )
                continue

            matched_del = any(
                is_path_within(t.path, dp) and (t.path == dp or t.allow_group_drilldown)
                for dp in delegation_paths
            )
            if matched_del:
                accessible.append(
                    AccessibleTenantOut(
                        tenant_id=t.id,
                        code=t.code,
                        name=t.name,
                        tenant_type=t.tenant_type,
                        path=t.path,
                        db_shard_key=t.db_shard_key,
                        is_home_tenant=False,
                        access_via="DELEGATION",
                    )
                )

        return accessible

    async def _validate_tenant_access(
        self,
        session: AsyncSession,
        user: User,
        target_tenant_id: str,
        *,
        now: datetime,
    ) -> Tenant:
        target_tenant = await self.tenants.get_tenant(session, target_tenant_id)
        if target_tenant.status != TenantStatus.ACTIVE.value:
            raise ForbiddenError(f"Target tenant '{target_tenant.code}' is not active.")
        if user.is_super_admin:
            return target_tenant
        if target_tenant.root_tenant_id != user.root_tenant_id:
            raise CrossTenantAccessError(
                "Tenant switch denied: cannot cross Group root_tenant_id boundary."
            )
        if target_tenant.id == user.tenant_id:
            return target_tenant

        accessible = await self.discover_accessible_tenants(session, user.id, now=now)
        if not any(item.tenant_id == target_tenant.id for item in accessible):
            raise CrossTenantAccessError(
                f"Tenant switch denied: user '{user.username}' lacks authorized scope "
                f"for '{target_tenant.code}'."
            )
        return target_tenant

    async def switch_tenant(
        self,
        session: AsyncSession,
        user_id: str,
        target_tenant_id: str,
        *,
        now: datetime | None = None,
    ) -> TokenPairResponse:
        """Switch active tenant context after strictly re-validating subtree & membership boundaries."""
        async with start_span(
            "auth.switch_tenant",
            service_name="iam-service",
            kind=SpanKind.INTERNAL,
            exporter=self.trace_exporter,
            attributes={"user_id": user_id, "target_tenant_id": target_tenant_id},
        ) as span:
            ref_time = ensure_utc(now) or utc_now()
            user = await self.org.get_user(session, user_id)
            self._assert_user_can_authenticate(user, now=ref_time)

            target_tenant = await self._validate_tenant_access(
                session, user, target_tenant_id, now=ref_time
            )

            # Check whether user has subtree read capability on this target tenant
            snapshot = await self.rbac.compile_snapshot(
                session, user.id, target_tenant.id, now=ref_time
            )
            allow_subtree = any(
                ds.allow_subtree_read for ds in snapshot.data_scopes.values()
            )

            pair = await self._issue_token_pair(
                session,
                user=user,
                effective_tenant=target_tenant,
                now=ref_time,
                allow_subtree_read=allow_subtree,
            )
            span.set_attributes(
                {
                    "effective_tenant_path": target_tenant.path,
                    "db_shard_key": target_tenant.db_shard_key,
                }
            )
            span.set_db_shard_key(target_tenant.db_shard_key)

            await self.audit.append_log(
                session,
                tenant_id=user.tenant_id,
                root_tenant_id=user.root_tenant_id,
                actor_id=user.id,
                action="auth.tenant.switch",
                resource_type="tenant",
                resource_id=target_tenant.id,
                is_cross_tenant=(target_tenant.id != user.tenant_id),
                target_tenant_id=target_tenant.id,
                after_snapshot={"effective_tenant_path": target_tenant.path},
            )
            return pair

    # ---- Refresh Token Rotation & Instant Kick-Out ----

    async def refresh_tokens(
        self,
        session: AsyncSession,
        req: RefreshRequest,
        *,
        now: datetime | None = None,
    ) -> TokenPairResponse:
        """Rotate a refresh token; detects replay of revoked tokens and kills the entire session family."""
        ref_time = ensure_utc(now) or utc_now()
        token_digest = hash_token(req.refresh_token)
        res = await session.execute(
            select(RefreshSession).where(RefreshSession.token_hash == token_digest)
        )
        rs = res.scalar_one_or_none()
        if rs is None:
            raise AuthenticationError("Invalid refresh token.")

        if rs.is_revoked:
            # Refresh token replay detected -> revoke entire token family immediately!
            fam_res = await session.execute(
                select(RefreshSession).where(
                    RefreshSession.family_id == rs.family_id,
                    RefreshSession.is_revoked.is_(False),
                )
            )
            for sibling in fam_res.scalars().all():
                sibling.is_revoked = True
                sibling.revoked_at = ref_time
            await session.commit()
            raise AuthenticationError(
                "Refresh token reuse detected or session was revoked; session family invalidated."
            )

        exp = ensure_utc(rs.expires_at)
        if exp is None or exp <= ref_time:
            rs.is_revoked = True
            rs.revoked_at = ref_time
            await session.commit()
            raise AuthenticationError("Refresh token has expired.")

        user = await self.org.get_user(session, rs.user_id)
        self._assert_user_can_authenticate(user, now=ref_time)
        effective_tenant = await self._validate_tenant_access(
            session, user, rs.effective_tenant_id, now=ref_time
        )

        # Revoke old refresh token and rotate into child session in the same family
        rs.is_revoked = True
        rs.revoked_at = ref_time
        await session.flush()

        return await self._issue_token_pair(
            session,
            user=user,
            effective_tenant=effective_tenant,
            now=ref_time,
            family_id=rs.family_id,
            mfa_verified_at=ensure_utc(rs.mfa_verified_at),
        )

    async def revoke_sessions(
        self,
        session: AsyncSession,
        *,
        user_id: str | None = None,
        refresh_token: str | None = None,
        all_sessions: bool = False,
        bump_perm_version: bool = False,
        actor_id: str = "system",
    ) -> int:
        """Logout a single refresh session or perform instant kick-out across all sessions."""
        now = utc_now()
        revoked_count = 0

        if refresh_token and not all_sessions:
            res = await session.execute(
                select(RefreshSession).where(
                    RefreshSession.token_hash == hash_token(refresh_token),
                    RefreshSession.is_revoked.is_(False),
                )
            )
            rs = res.scalar_one_or_none()
            if rs is not None:
                rs.is_revoked = True
                rs.revoked_at = now
                revoked_count = 1
                user_id = user_id or rs.user_id
        elif user_id:
            res = await session.execute(
                select(RefreshSession).where(
                    RefreshSession.user_id == user_id,
                    RefreshSession.is_revoked.is_(False),
                )
            )
            for rs in res.scalars().all():
                rs.is_revoked = True
                rs.revoked_at = now
                revoked_count += 1

        if user_id and bump_perm_version:
            user = await self.org.get_user(session, user_id)
            new_ver = await self.rbac.bump_perm_version(session, user.id, user.root_tenant_id)
            await self.audit.append_log(
                session,
                tenant_id=user.tenant_id,
                root_tenant_id=user.root_tenant_id,
                actor_id=actor_id,
                action="auth.kick_out",
                resource_type="user",
                resource_id=user.id,
                after_snapshot={
                    "revoked_sessions": revoked_count,
                    "new_perm_version": new_ver,
                },
            )

        await session.flush()
        return revoked_count

    # ---- TOTP MFA Enrollment, Verification & Step-Up ----

    async def enroll_mfa(
        self,
        session: AsyncSession,
        user_id: str,
        *,
        enable_immediately: bool = True,
    ) -> MFAEnrollResponse:
        user = await self.org.get_user(session, user_id)
        secret = generate_totp_secret()
        user.mfa_secret_enc = encrypt_field(secret, self.settings.get_encryption_key_bytes())
        if enable_immediately:
            user.mfa_enabled = True
        await session.flush()

        await self.audit.append_log(
            session,
            tenant_id=user.tenant_id,
            root_tenant_id=user.root_tenant_id,
            actor_id=user.id,
            action="auth.mfa.enroll",
            resource_type="user",
            resource_id=user.id,
            after_snapshot={"mfa_enabled": user.mfa_enabled},
        )
        return MFAEnrollResponse(
            user_id=user.id,
            secret=secret,
            provisioning_uri=build_totp_provisioning_uri(secret, user.username),
        )

    async def verify_mfa_step_up(
        self,
        session: AsyncSession,
        user_id: str,
        totp_code: str,
        *,
        refresh_token: str | None = None,
        now: datetime | None = None,
    ) -> StepUpCheckResponse:
        ref_time = ensure_utc(now) or utc_now()
        user = await self.org.get_user(session, user_id)
        if not user.mfa_secret_enc:
            raise ValidationError("User is not enrolled in TOTP MFA.")

        secret = decrypt_field(user.mfa_secret_enc, self.settings.get_encryption_key_bytes())
        if not verify_totp_code(secret, totp_code):
            raise MFARequiredError("Invalid TOTP code for MFA step-up.")

        user.mfa_enabled = True

        # Record step-up timestamp on the active refresh session
        if refresh_token:
            res = await session.execute(
                select(RefreshSession).where(
                    RefreshSession.token_hash == hash_token(refresh_token),
                    RefreshSession.user_id == user.id,
                    RefreshSession.is_revoked.is_(False),
                )
            )
            rs = res.scalar_one_or_none()
            if rs is not None:
                rs.mfa_verified_at = ref_time
        else:
            res = await session.execute(
                select(RefreshSession)
                .where(
                    RefreshSession.user_id == user.id,
                    RefreshSession.is_revoked.is_(False),
                )
                .order_by(desc(RefreshSession.created_at))
                .limit(1)
            )
            rs = res.scalar_one_or_none()
            if rs is not None:
                rs.mfa_verified_at = ref_time

        await session.flush()
        return StepUpCheckResponse(
            verified=True,
            mfa_verified_at=ref_time,
            reason="TOTP MFA step-up verified.",
        )

    async def check_step_up_status(
        self,
        session: AsyncSession,
        user_id: str,
        *,
        refresh_token: str | None = None,
        now: datetime | None = None,
    ) -> StepUpCheckResponse:
        ref_time = ensure_utc(now) or utc_now()
        stmt = select(RefreshSession).where(
            RefreshSession.user_id == user_id,
            RefreshSession.is_revoked.is_(False),
        )
        if refresh_token:
            stmt = stmt.where(RefreshSession.token_hash == hash_token(refresh_token))
        else:
            stmt = stmt.order_by(desc(RefreshSession.created_at)).limit(1)

        rs = (await session.execute(stmt)).scalar_one_or_none()
        if rs is None or rs.mfa_verified_at is None:
            return StepUpCheckResponse(
                verified=False,
                mfa_verified_at=None,
                reason="No recent MFA step-up verification found.",
            )

        verified_at = ensure_utc(rs.mfa_verified_at)
        assert verified_at is not None
        age_seconds = (ref_time - verified_at).total_seconds()
        if age_seconds <= self.settings.step_up_mfa_ttl_seconds:
            return StepUpCheckResponse(
                verified=True,
                mfa_verified_at=verified_at,
                reason="Step-up MFA verification is within valid TTL window.",
            )
        return StepUpCheckResponse(
            verified=False,
            mfa_verified_at=verified_at,
            reason="Step-up MFA verification has expired; re-verification required.",
        )

    # ---- OIDC SSO Login ----

    async def login_with_oidc(
        self,
        session: AsyncSession,
        req: OIDCLoginRequest,
        *,
        now: datetime | None = None,
    ) -> TokenPairResponse:
        ref_time = ensure_utc(now) or utc_now()
        verifier = self.oidc_registry.get(req.provider)
        claims = verifier.verify_id_token(req.id_token)

        stmt = select(User).where(
            User.oidc_provider == claims.provider,
            User.oidc_sub == claims.sub,
        )
        if req.root_tenant_id:
            stmt = stmt.where(User.root_tenant_id == req.root_tenant_id)
        user = (await session.execute(stmt)).scalar_one_or_none()

        # Fallback: match by encrypted email blind index
        if user is None and claims.email:
            email_idx = blind_index_hmac(claims.email, self.settings.blind_index_secret)
            email_stmt = select(User).where(User.email_hash == email_idx)
            if req.root_tenant_id:
                email_stmt = email_stmt.where(User.root_tenant_id == req.root_tenant_id)
            user = (await session.execute(email_stmt)).scalar_one_or_none()
            if user is not None:
                user.oidc_provider = claims.provider
                user.oidc_sub = claims.sub

        if user is None:
            raise AuthenticationError(
                f"No IAM user mapped for OIDC identity ({claims.provider}:{claims.sub})."
            )

        self._assert_user_can_authenticate(user, now=ref_time)

        if req.target_tenant_id and req.target_tenant_id != user.tenant_id:
            effective_tenant = await self._validate_tenant_access(
                session, user, req.target_tenant_id, now=ref_time
            )
        else:
            effective_tenant = await self.tenants.get_tenant(session, user.tenant_id)

        pair = await self._issue_token_pair(
            session,
            user=user,
            effective_tenant=effective_tenant,
            now=ref_time,
        )

        await self.audit.append_log(
            session,
            tenant_id=effective_tenant.id,
            root_tenant_id=effective_tenant.root_tenant_id,
            actor_id=user.id,
            action="auth.oidc.login",
            resource_type="session",
            resource_id=user.id,
            after_snapshot={"provider": claims.provider, "sub": claims.sub},
        )
        return pair

    # ---- M2M / IoT / AI Agent API Keys ----

    async def create_api_key(
        self,
        session: AsyncSession,
        req: ApiKeyCreateRequest,
        *,
        actor_id: str = "system",
    ) -> ApiKeyCreateResponse:
        tenant = await self.tenants.get_tenant(session, req.tenant_id)
        try:
            ActorType(req.actor_type)
        except ValueError as exc:
            raise ValidationError(f"Unsupported actor_type '{req.actor_type}'.") from exc

        raw_key = generate_opaque_token("ehs_ak_")
        key_prefix = raw_key[:14]

        api_key = ApiKey(
            tenant_id=tenant.id,
            root_tenant_id=tenant.root_tenant_id,
            name=req.name,
            key_prefix=key_prefix,
            key_hash=hash_token(raw_key),
            scopes=list(dict.fromkeys(req.scopes)),
            actor_type=req.actor_type,
            service_user_id=req.service_user_id,
            expires_at=ensure_utc(req.expires_at),
            is_active=True,
        )
        session.add(api_key)
        await session.flush()

        await self.audit.append_log(
            session,
            tenant_id=tenant.id,
            root_tenant_id=tenant.root_tenant_id,
            actor_id=actor_id,
            action="auth.api_key.create",
            resource_type="api_key",
            resource_id=api_key.id,
            after_snapshot={
                "name": api_key.name,
                "key_prefix": api_key.key_prefix,
                "scopes": api_key.scopes,
                "actor_type": api_key.actor_type,
            },
        )
        return ApiKeyCreateResponse(
            id=api_key.id,
            tenant_id=api_key.tenant_id,
            root_tenant_id=api_key.root_tenant_id,
            name=api_key.name,
            key_prefix=api_key.key_prefix,
            raw_api_key=raw_key,
            scopes=list(api_key.scopes),
            actor_type=api_key.actor_type,
            expires_at=api_key.expires_at,
        )

    async def authenticate_api_key(
        self,
        session: AsyncSession,
        raw_api_key: str,
        *,
        now: datetime | None = None,
    ) -> ApiKeyAuthResponse:
        ref_time = ensure_utc(now) or utc_now()
        res = await session.execute(
            select(ApiKey).where(ApiKey.key_hash == hash_token(raw_api_key))
        )
        api_key = res.scalar_one_or_none()
        if api_key is None or not api_key.is_active:
            raise AuthenticationError("Invalid or revoked API key.")

        exp = ensure_utc(api_key.expires_at)
        if exp is not None and exp <= ref_time:
            raise AuthenticationError("API key has expired.")

        tenant = await self.tenants.get_tenant(session, api_key.tenant_id)
        if tenant.status != TenantStatus.ACTIVE.value:
            raise ForbiddenError("Tenant associated with API key is not active.")

        api_key.last_used_at = ref_time
        await session.flush()

        actor_enum = ActorType(api_key.actor_type)
        principal_id = api_key.service_user_id or f"apikey:{api_key.id}"
        ctx = TenantContext(
            user_id=principal_id,
            actor_tenant_id=tenant.id,
            effective_tenant_id=tenant.id,
            root_tenant_id=tenant.root_tenant_id,
            effective_tenant_path=tenant.path,
            db_shard_key=tenant.db_shard_key,
            perm_version=1,
            trace_id=get_current_trace_id() or generate_uuid7(),
            actor_type=actor_enum,
            agent_tool_ceiling=list(api_key.scopes) if actor_enum == ActorType.AI_AGENT else None,
        )
        access_token = create_access_token(
            ctx,
            self.token_config,
            extra_claims={"api_key_id": api_key.id, "scopes": list(api_key.scopes)},
        )
        signed_ctx = sign_internal_context(ctx, self.settings.internal_context_secret)

        return ApiKeyAuthResponse(
            api_key_id=api_key.id,
            tenant_id=tenant.id,
            root_tenant_id=tenant.root_tenant_id,
            tenant_path=tenant.path,
            db_shard_key=tenant.db_shard_key,
            actor_type=api_key.actor_type,
            scopes=list(api_key.scopes),
            access_token=access_token,
            signed_internal_context=signed_ctx,
        )

    async def get_api_key(self, session: AsyncSession, api_key_id: str) -> ApiKey:
        res = await session.execute(select(ApiKey).where(ApiKey.id == api_key_id))
        api_key = res.scalar_one_or_none()
        if api_key is None:
            raise NotFoundError(f"API key '{api_key_id}' not found.")
        return api_key

    async def revoke_api_key(
        self,
        session: AsyncSession,
        api_key_id: str,
        *,
        actor_id: str = "system",
    ) -> ApiKey:
        res = await session.execute(select(ApiKey).where(ApiKey.id == api_key_id))
        api_key = res.scalar_one_or_none()
        if api_key is None:
            raise NotFoundError(f"API key '{api_key_id}' not found.")
        api_key.is_active = False
        await session.flush()
        await self.audit.append_log(
            session,
            tenant_id=api_key.tenant_id,
            root_tenant_id=api_key.root_tenant_id,
            actor_id=actor_id,
            action="auth.api_key.revoke",
            resource_type="api_key",
            resource_id=api_key.id,
            after_snapshot={"is_active": False},
        )
        return api_key

    async def change_password(
        self,
        session: AsyncSession,
        user_id: str,
        old_password: str,
        new_password: str,
    ) -> dict[str, str]:
        """Self-service password change verifying current password and writing an audit entry."""
        user = await self.org.get_user(session, user_id)
        if not verify_password(old_password, user.password_hash):
            raise AuthenticationError("Current password is incorrect.")
        user.password_hash = hash_password(
            new_password, iterations=self.settings.pbkdf2_iterations
        )
        await session.flush()
        await self.audit.append_log(
            session,
            tenant_id=user.tenant_id,
            root_tenant_id=user.root_tenant_id,
            actor_id=user.id,
            action="auth.change_password",
            resource_type="user",
            resource_id=user.id,
            after_snapshot={"changed": True},
        )
        return {"user_id": user.id, "status": "PASSWORD_CHANGED"}
