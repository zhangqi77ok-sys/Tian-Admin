"""FastAPI application factory for the EHS IAM control-plane microservice."""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncEngine
from tian_auth_sdk.events import EventBus, InMemoryEventBus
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
    """Create a configured iam-service FastAPI application with tracing, CORS, DB, & EventBus."""
    cfg = settings or IAMSettings()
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
        nacos_client = None
        if os.getenv("NACOS_ENABLED", "false").lower() == "true":
            from iam_service.services.nacos_client import NacosBootstrapClient

            nacos_client = NacosBootstrapClient(
                server_addr=os.getenv("NACOS_SERVER_ADDR", "http://nacos:8848"),
                service_name=cfg.service_name,
                port=int(os.getenv("IAM_PORT", "8001")),
                group=os.getenv("NACOS_GROUP", "DEFAULT_GROUP"),
                namespace=os.getenv("NACOS_NAMESPACE", "public"),
            )
            nacos_client.start()
        try:
            yield
        finally:
            if nacos_client is not None:
                await nacos_client.stop()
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
    from tian_kernel.messaging import InMemoryEventBroker
    from tian_kernel.plugins import ModulePluginRegistry
    from tian_kernel.storage_router import DynamicEngineRegistry, StorageTopologyRouter

    kernel_broker = InMemoryEventBroker()
    app.state.kernel_broker = kernel_broker
    app.state.config_center = DistributedConfigCenter(broker=kernel_broker)
    app.state.storage_router = StorageTopologyRouter(DynamicEngineRegistry(default_engine=db.engine))
    app.state.plugin_registry = ModulePluginRegistry(broker=kernel_broker)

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
    async def readyz() -> dict[str, str]:
        return {"status": "ready", "service": cfg.service_name}

    app.include_router(tenant_router)
    app.include_router(org_router)
    app.include_router(auth_router)
    app.include_router(rbac_router)
    app.include_router(governance_router)
    app.include_router(deny_rule_router)
    app.include_router(audit_router)
    app.include_router(internal_router)
    app.include_router(trace_router)
    app.include_router(dict_router)
    app.include_router(menu_router)
    app.include_router(position_router)
    app.include_router(form_router)
    app.include_router(workflow_router)
    app.include_router(storage_router)
    app.include_router(platform_router)

    return app


def get_default_app() -> FastAPI:
    """ASGI factory entrypoint for uvicorn (`uvicorn iam_service.main:get_default_app --factory`)."""
    return create_app()
