"""FastAPI application factory for the EHS IAM control-plane microservice."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncEngine
from tian_auth_sdk.events import EventBus, InMemoryEventBus
from tian_auth_sdk.governance import install_service_governance
from tian_auth_sdk.plugin_kit import BackendPlugin, BackendPluginRegistry
from tian_auth_sdk.rls import system_bypass_scope
from tian_auth_sdk.service_auth import assert_strong_secret, install_service_auth
from tian_auth_sdk.telemetry import (
    SPAN_ID_HEADER,
    TRACE_ID_HEADER,
    TRACEPARENT_HEADER,
    InMemoryTraceStore,
    TracingMiddleware,
    attach_sql_tracing,
)

from iam_service.api import (
    audit_router,
    auth_router,
    deny_rule_router,
    dict_router,
    form_router,
    governance_router,
    internal_router,
    menu_router,
    org_router,
    platform_router,
    position_router,
    rbac_router,
    storage_router,
    tenant_router,
    trace_router,
    workflow_router,
)
from iam_service.api.deps import IAMContainer
from iam_service.config import IAMSettings
from iam_service.database import IAMDatabase
from iam_service.exceptions import IAMError
from iam_service.services.auth_service import OIDCProviderRegistry

DEFAULT_CORS_ORIGINS = [
    "http://localhost:5173",
    "http://127.0.0.1:5173",
]


def create_app(
    *,
    engine: AsyncEngine | None = None,
    database_url: str | None = None,
    event_bus: EventBus | None = None,
    trace_store: InMemoryTraceStore | None = None,
    settings: IAMSettings | None = None,
    oidc_registry: OIDCProviderRegistry | None = None,
    auto_create_schema: bool = False,
    cors_origins: list[str] | None = None,
) -> FastAPI:
    """创建 IAM 应用；启动期先校验密钥，公开开发默认值一律拒绝。

    JWT、内部上下文与盲索引三把密钥任一为空、占位符或已知开发
    默认值，且未显式声明本地开发（TIAN_ALLOW_DEV_SECRETS=true），
    直接拒绝启动，避免签发任何人都能伪造的令牌与内部上下文。
    """
    cfg = settings or IAMSettings()
    assert_strong_secret("JWT_SECRET/IAM_JWT_SECRET", cfg.jwt_secret)
    assert_strong_secret("INTERNAL_AUTH_SECRET", cfg.internal_context_secret)
    assert_strong_secret("IAM_BLIND_INDEX_SECRET", cfg.blind_index_secret)
    owns_engine = engine is None
    if engine is not None:
        db = IAMDatabase(engine)
    else:
        db = IAMDatabase.from_url(database_url or cfg.database_url)

    bus: EventBus = event_bus if event_bus is not None else InMemoryEventBus()
    store = trace_store if trace_store is not None else InMemoryTraceStore()
    attach_sql_tracing(
        db.engine.sync_engine,
        service_name=cfg.service_name,
        db_shard_key="iam_catalog",
        exporter=store,
    )

    container = IAMContainer.build(
        db=db,
        settings=cfg,
        event_bus=bus,
        trace_store=store,
        oidc_registry=oidc_registry,
    )

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        if auto_create_schema:
            await db.init_schema()
        try:
            yield
        finally:
            if owns_engine:
                await db.dispose()

    app = FastAPI(
        title="Tian IAM Control-Plane Microservice",
        version="0.1.0",
        lifespan=lifespan,
    )

    app.state.container = container
    app.state.db = db
    app.state.event_bus = bus
    app.state.trace_store = store
    app.state.settings = cfg
    app.state.snapshot_provider = container.snapshot_provider

    # v2 Microkernel control-plane registries (hot-reload config, dynamic storage topology, L2 plugins)
    from tian_kernel.config_center import DistributedConfigCenter
    from tian_kernel.idempotency import attach_idempotency_middleware
    from tian_kernel.interceptors import RouteAllowlist, TenantRateLimiter
    from tian_kernel.messaging import InMemoryEventBroker
    from tian_kernel.openapi_auth import OpenAppRegistry
    from tian_kernel.plugins import ModulePluginRegistry
    from tian_kernel.storage_router import DynamicEngineRegistry, StorageTopologyRouter

    attach_idempotency_middleware(app)
    install_service_governance(app, service_name=cfg.service_name)
    install_service_auth(
        app,
        exempt_paths={
            "/api/v1/auth/login",
            "/api/v1/auth/refresh",
            "/api/v1/auth/api-key",
            "/api/v1/auth/jwks",
            "/.well-known/jwks.json",
        },
        exempt_prefixes=("/api/v1/auth/oidc",),
        exempt_regexes=(r"^/api/v1/files/[^/]+/content$",),
        # 签发与验签必须同一口径：IAM 以 cfg 密钥签发令牌与内部
        # 上下文，中间件就用同一份校验，不再只认环境变量而分叉。
        jwt_secret=cfg.jwt_secret,
        internal_secret=cfg.internal_context_secret,
        jwt_issuer=cfg.jwt_issuer,
    )
    kernel_broker = InMemoryEventBroker()
    app.state.kernel_broker = kernel_broker
    app.state.config_center = DistributedConfigCenter(broker=kernel_broker)
    app.state.storage_router = StorageTopologyRouter(DynamicEngineRegistry(default_engine=db.engine))
    app.state.plugin_registry = ModulePluginRegistry(broker=kernel_broker)
    app.state.allowlist = RouteAllowlist()
    app.state.rate_limiter = TenantRateLimiter()
    # OpenAPI OAuth 令牌密钥：优先专用环境变量，否则复用已校验的 JWT 密钥，
    # 不使用任何公开开发默认值。
    import os as _os

    app.state.open_app_registry = OpenAppRegistry(
        oauth_jwt_secret=_os.getenv("OPENAPI_OAUTH_JWT_SECRET", "").strip() or cfg.jwt_secret
    )

    # TracingMiddleware runs inside CORSMiddleware so CORS headers & exposed trace headers
    # are present on every response (including 4xx/5xx errors and OPTIONS preflights).
    app.add_middleware(
        TracingMiddleware,
        service_name=cfg.service_name,
        exporter=store,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins if cors_origins is not None else DEFAULT_CORS_ORIGINS,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=[TRACE_ID_HEADER, SPAN_ID_HEADER, TRACEPARENT_HEADER],
    )

    @app.exception_handler(IAMError)
    async def iam_error_handler(_request: Request, exc: IAMError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={"detail": exc.message, "code": exc.code},
        )

    @app.get("/healthz", tags=["health"])
    async def healthz() -> dict[str, str]:
        return {"status": "ok", "service": cfg.service_name}

    @app.get("/readyz", tags=["health"])
    async def readyz() -> JSONResponse:
        from sqlalchemy import text as _sa_text

        checks: dict[str, str] = {}
        ok = True
        try:
            # 就绪探针是无 ctx 的系统检查，显式 bypass
            with system_bypass_scope():
                async with db.session_factory() as sess:
                    await sess.execute(_sa_text("SELECT 1"))
            checks["postgres"] = "ok"
        except Exception as exc:
            checks["postgres"] = f"error: {exc}"
            ok = False
        return JSONResponse(
            status_code=200 if ok else 503,
            content={"status": "ready" if ok else "degraded", "service": cfg.service_name, "checks": checks},
        )

    # 通过插件注册中心按模块分组挂载，支持通过 DISABLED_PLUGINS 环境变量按需裁剪非内核能力
    plugin_registry = BackendPluginRegistry()
    plugin_registry.register(
        BackendPlugin(
            id="core-iam",
            name="租户与零信任权限内核",
            tier="L0_KERNEL",
            description="租户树、组织岗位、认证鉴权、RBAC/ABAC、数据拒绝规则、菜单、字典与不可篡改审计",
            routers=(
                tenant_router,
                org_router,
                auth_router,
                rbac_router,
                governance_router,
                deny_rule_router,
                audit_router,
                dict_router,
                menu_router,
                position_router,
            ),
        )
    ).register(
        BackendPlugin(
            id="lowcode-forms",
            name="动态表单引擎",
            tier="L1_MODULE",
            description="基于 JSON Schema 的表单设计、校验与业务数据台账",
            routers=(form_router,),
        )
    ).register(
        BackendPlugin(
            id="lowcode-workflows",
            name="审批流程引擎",
            tier="L1_MODULE",
            description="可视化审批流编排、条件分支、会签/或签与待办任务流转",
            routers=(workflow_router,),
        )
    ).register(
        BackendPlugin(
            id="object-storage",
            name="多渠道对象存储",
            tier="L1_MODULE",
            description="动态切换 RustFS/MinIO/OSS/本地存储并保护历史文件可访问性",
            routers=(storage_router,),
        )
    ).register(
        BackendPlugin(
            id="observability-kernel",
            name="全链路追踪与微内核管控",
            tier="L0_KERNEL",
            description="W3C Traceparent 链路排查、内部上下文接口与微内核配置",
            routers=(internal_router, trace_router, platform_router),
        )
    )
    plugin_registry.mount_all(app)

    return app


def get_default_app() -> FastAPI:
    """ASGI factory entrypoint for uvicorn (`uvicorn iam_service.main:get_default_app --factory`)."""
    return create_app()
