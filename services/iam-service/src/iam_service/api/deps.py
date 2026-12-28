"""iam-service 的 FastAPI 依赖容器与会话/鉴权上下文辅助函数。"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator, Callable, Coroutine
from dataclasses import dataclass
from typing import Any

from fastapi import Depends, HTTPException, Request
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from tian_auth_sdk.context import TenantContext, get_tenant_context, tenant_context_scope
from tian_auth_sdk.events import EventBus, InMemoryEventBus
from tian_auth_sdk.pep import INTERNAL_CONTEXT_HEADER
from tian_auth_sdk.telemetry import InMemoryTraceStore
from tian_auth_sdk.token import verify_internal_context

from iam_service.config import IAMSettings
from iam_service.database import IAMDatabase
from iam_service.exceptions import AuthenticationError
from iam_service.services.audit_service import AuditService
from iam_service.services.auth_service import AuthService, OIDCProviderRegistry
from iam_service.services.dict_service import DictService
from iam_service.services.governance_service import GovernanceService
from iam_service.services.menu_service import MenuService
from iam_service.services.org_service import OrgService
from iam_service.services.position_service import PositionService
from iam_service.services.rbac_compiler import (
    IAMDirectSnapshotProvider,
    RBACCompilerService,
)
from iam_service.services.tenant_service import TenantService


@dataclass
class IAMContainer:
    """Service container wired into FastAPI app.state."""

    settings: IAMSettings
    db: IAMDatabase
    event_bus: EventBus
    trace_store: InMemoryTraceStore
    oidc_registry: OIDCProviderRegistry
    audit_service: AuditService
    tenant_service: TenantService
    org_service: OrgService
    rbac_compiler: RBACCompilerService
    governance_service: GovernanceService
    auth_service: AuthService
    dict_service: DictService
    menu_service: MenuService
    position_service: PositionService
    snapshot_provider: IAMDirectSnapshotProvider

    @classmethod
    def build(
        cls,
        *,
        db: IAMDatabase,
        settings: IAMSettings | None = None,
        event_bus: EventBus | None = None,
        trace_store: InMemoryTraceStore | None = None,
        oidc_registry: OIDCProviderRegistry | None = None,
    ) -> IAMContainer:
        cfg = settings or IAMSettings()
        bus: EventBus = event_bus if event_bus is not None else InMemoryEventBus()
        store = trace_store if trace_store is not None else InMemoryTraceStore()
        oidc = oidc_registry or OIDCProviderRegistry()

        audit_svc = AuditService()
        tenant_svc = TenantService(cfg, audit_svc)
        org_svc = OrgService(cfg, audit_svc)
        rbac_svc = RBACCompilerService(tenant_svc, org_svc, audit_svc, trace_exporter=store)
        gov_svc = GovernanceService(
            tenant_svc, org_svc, rbac_svc, audit_svc, bus, trace_exporter=store
        )
        auth_svc = AuthService(
            cfg, tenant_svc, org_svc, rbac_svc, audit_svc, oidc, trace_exporter=store
        )
        dict_svc = DictService()
        menu_svc = MenuService(org_svc, tenant_svc, rbac_svc)
        pos_svc = PositionService(tenant_svc, org_svc)
        provider = IAMDirectSnapshotProvider(db.session_factory, rbac_svc)

        return cls(
            settings=cfg,
            db=db,
            event_bus=bus,
            trace_store=store,
            oidc_registry=oidc,
            audit_service=audit_svc,
            tenant_service=tenant_svc,
            org_service=org_svc,
            rbac_compiler=rbac_svc,
            governance_service=gov_svc,
            auth_service=auth_svc,
            dict_service=dict_svc,
            menu_service=menu_svc,
            position_service=pos_svc,
            snapshot_provider=provider,
        )


def get_container(request: Request) -> IAMContainer:
    return request.app.state.container


def is_platform_superadmin(ctx: TenantContext | None) -> bool:
    """判断当前上下文是否为平台级超级管理员（基于签发 JWT 中不可篡改的 effective_tenant_path）。"""
    return ctx is not None and ctx.effective_tenant_path.strip("/") == "platform"


def resolve_scoped_root_tenant_id(
    ctx: TenantContext | None,
    requested_root_tenant_id: str | None = None,
) -> str | None:
    """水平越权防线：非平台超管强制锁定在本集团 root_tenant_id 内，严禁跨集团探测。"""
    if ctx is None or is_platform_superadmin(ctx):
        return requested_root_tenant_id
    if requested_root_tenant_id and requested_root_tenant_id != ctx.root_tenant_id:
        raise HTTPException(
            status_code=403,
            detail="禁止跨集团访问其他租户数据",
        )
    return ctx.root_tenant_id


async def get_session(
    request: Request,
    container: IAMContainer = Depends(get_container),
) -> AsyncIterator[AsyncSession]:
    async with container.db.session_factory() as session:
        try:
            ctx = get_tenant_context()
            if ctx is not None and session.bind is not None and session.bind.dialect.name == "postgresql":
                allow_sub = ctx.allow_subtree_read or is_platform_superadmin(ctx)
                await session.execute(
                    text(
                        "SELECT "
                        "set_config('app.system_bypass', 'false', true), "
                        "set_config('app.current_tenant_id', :tid, true), "
                        "set_config('app.current_root_tenant_id', :rtid, true), "
                        "set_config('app.allow_subtree_read', :subtree, true), "
                        "set_config('app.current_user_id', :uid, true)"
                    ),
                    {
                        "tid": ctx.effective_tenant_id,
                        "rtid": ctx.root_tenant_id,
                        "subtree": "true" if allow_sub else "false",
                        "uid": ctx.user_id,
                    },
                )
            yield session
            if (
                request.method not in ("GET", "HEAD", "OPTIONS")
                or session.new
                or session.dirty
                or session.deleted
            ):
                await session.commit()
        except Exception:
            await session.rollback()
            raise


async def get_optional_actor_ctx(
    request: Request,
    container: IAMContainer = Depends(get_container),
) -> AsyncIterator[TenantContext | None]:
    ctx: TenantContext | None = None
    signed = request.headers.get(INTERNAL_CONTEXT_HEADER)
    if signed:
        try:
            ctx = verify_internal_context(signed, container.settings.internal_context_secret)
        except Exception as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
    else:
        auth = request.headers.get("Authorization")
        if auth and auth.lower().startswith("bearer "):
            token = auth[7:].strip()
            try:
                ctx = container.auth_service.verify_bearer_token(token)
            except AuthenticationError as exc:
                raise HTTPException(status_code=401, detail=exc.message) from exc

    if ctx is not None:
        with tenant_context_scope(ctx):
            yield ctx
    else:
        yield None


def require_actor_ctx(
    ctx: TenantContext | None = Depends(get_optional_actor_ctx),
) -> TenantContext:
    if ctx is None:
        raise HTTPException(
            status_code=401,
            detail="Authentication required (Bearer token or X-Internal-Context header).",
        )
    return ctx


def require_platform_superadmin(
    ctx: TenantContext = Depends(require_actor_ctx),
) -> TenantContext:
    """垂直越权防线：平台级管理接口（存储配置、分片路由、菜单写入等）仅限平台超管。"""
    if not is_platform_superadmin(ctx):
        raise HTTPException(
            status_code=403,
            detail="仅平台超级管理员可执行此操作",
        )
    return ctx


def get_actor_id(
    request: Request,
    ctx: TenantContext | None = Depends(get_optional_actor_ctx),
) -> str:
    if ctx is not None:
        return ctx.user_id
    return request.headers.get("X-Actor-Id", "system")


def service_auth_required() -> bool:
    """Mirror the service-auth middleware switch (compose sets it to true)."""
    return os.getenv("SERVICE_AUTH_REQUIRED", "false").lower() in {"1", "true", "yes"}


async def ensure_permission(
    container: IAMContainer,
    session: AsyncSession,
    ctx: TenantContext | None,
    *codes: str,
) -> None:
    """Vertical-escalation guard for IAM administration endpoints.

    - Platform super admin (signed ctx on the platform tenant) always passes.
    - An authenticated actor must hold at least one of ``codes`` (or ``*``)
      in the RBAC snapshot compiled for their effective tenant.
    - No ctx: rejected when SERVICE_AUTH_REQUIRED=true (production/compose).
      When auth is explicitly disabled (zero-Docker local dev / tests that
      bootstrap data before any account exists) the call is allowed, matching
      the middleware's fail-open dev mode; flipping that default to
      fail-closed is tracked as the next P0 item.
    """
    if ctx is None:
        if service_auth_required():
            raise HTTPException(status_code=401, detail="Authentication required.")
        return
    if is_platform_superadmin(ctx):
        return
    try:
        snapshot = await container.rbac_compiler.compile_snapshot(
            session, ctx.user_id, ctx.effective_tenant_id
        )
    except Exception as exc:  # inactive user / tenant, contractor guard, ...
        raise HTTPException(status_code=403, detail=f"无权执行此操作：{exc}") from exc
    granted = set(snapshot.action_perms)
    if "*" in granted or granted.intersection(codes):
        return
    raise HTTPException(
        status_code=403,
        detail=f"缺少所需权限：{' / '.join(codes)}",
    )


def require_permission(
    *codes: str,
) -> Callable[..., Coroutine[Any, Any, TenantContext | None]]:
    """FastAPI dependency factory: actor must hold one of ``codes``."""

    async def _dependency(
        ctx: TenantContext | None = Depends(get_optional_actor_ctx),
        session: AsyncSession = Depends(get_session),
        container: IAMContainer = Depends(get_container),
    ) -> TenantContext | None:
        await ensure_permission(container, session, ctx, *codes)
        return ctx

    return _dependency


async def ensure_grantable_permissions(
    container: IAMContainer,
    session: AsyncSession,
    ctx: TenantContext | None,
    codes: list[str] | None,
) -> None:
    """Delegated-admin ceiling: a non-platform actor may only put permission
    codes they themselves hold into a role (otherwise role:manage alone is a
    mint-any-permission escalation). Platform super admin and the explicit
    auth-disabled dev mode are unrestricted, mirroring ensure_permission."""
    if not codes or ctx is None or is_platform_superadmin(ctx):
        return
    try:
        snapshot = await container.rbac_compiler.compile_snapshot(
            session, ctx.user_id, ctx.effective_tenant_id
        )
    except Exception as exc:
        raise HTTPException(status_code=403, detail=f"无权执行此操作：{exc}") from exc
    granted = set(snapshot.action_perms)
    if "*" in granted:
        return
    excess = sorted(set(codes) - granted)
    if excess:
        raise HTTPException(
            status_code=403,
            detail=f"不能授予自己未持有的权限：{', '.join(excess)}",
        )


def ensure_same_root(
    ctx: TenantContext | None,
    target_root_tenant_id: str,
    *,
    detail: str = "禁止跨集团操作其他租户数据",
) -> None:
    """水平越权防线：非平台操作者只能在本集团 root 内操作。"""
    if ctx is None or is_platform_superadmin(ctx):
        return
    if target_root_tenant_id != ctx.root_tenant_id:
        raise HTTPException(status_code=403, detail=detail)


def ensure_authenticated_or_dev(ctx: TenantContext | None) -> None:
    """业务端点身份防线：生产模式（SERVICE_AUTH_REQUIRED=true）无签名 ctx 一律 401。

    显式关闭鉴权的本地开发模式保持兼容（与中间件 fail-open 一致），
    该默认改 fail-closed 是路线图下一项 P0，此处不提前改变开发体验。
    """
    if ctx is None and service_auth_required():
        raise HTTPException(status_code=401, detail="Authentication required.")


def resolve_actor_id(ctx: TenantContext | None, claimed_id: str) -> str:
    """身份只认签名 ctx：请求体里的 reporter/initiator/actor 一律被覆盖。

    仅在无 ctx 的本地开发模式下回退到请求体声明值，保持旧调试路径可用。
    """
    return ctx.user_id if ctx is not None else claimed_id
