"""Tian 微服务可复用的零信任 JWT / HMAC 内部上下文鉴权中间件。

鉴权开关默认 fail-closed：SERVICE_AUTH_REQUIRED 未设置时视为开启，
只有显式设为 false/0/no/off 才关闭（本地开发与存量测试的 opt-out）。
漏配环境变量绝不能让全部端点匿名放行。
"""

from __future__ import annotations

import os
import re
import uuid
from collections.abc import Iterable

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from tian_auth_sdk.context import TenantContext, tenant_context_scope
from tian_auth_sdk.pep import INTERNAL_CONTEXT_HEADER
from tian_auth_sdk.revocation import RevocationStore, get_revocation_store
from tian_auth_sdk.token import (
    TokenConfig,
    TokenError,
    verify_access_token,
    verify_internal_context,
)

DEFAULT_EXEMPT_PATHS = frozenset({"/healthz", "/readyz", "/metrics", "/openapi.json", "/docs", "/redoc"})

_AUTH_DISABLED_VALUES = frozenset({"0", "false", "no", "off"})


def service_auth_required() -> bool:
    """服务鉴权是否开启：默认开启（fail-closed），仅显式关闭值才放行。

    全系统唯一判定入口，中间件与各服务内的守卫都应复用本函数，
    避免多处各写一份默认值导致口径漂移。
    """
    return os.getenv("SERVICE_AUTH_REQUIRED", "true").strip().lower() not in _AUTH_DISABLED_VALUES


def _build_ctx_from_claims(claims: dict) -> TenantContext:
    user_id = str(claims.get("user_id") or claims.get("sub") or "")
    actor_tid = str(claims.get("actor_tenant_id") or claims.get("effective_tenant_id") or claims.get("tenant_id") or "platform")
    eff_tid = str(claims.get("effective_tenant_id") or actor_tid)
    root_tid = str(claims.get("root_tenant_id") or eff_tid)
    path = str(claims.get("effective_tenant_path") or f"/{root_tid}/")
    return TenantContext(
        user_id=user_id,
        actor_tenant_id=actor_tid,
        effective_tenant_id=eff_tid,
        root_tenant_id=root_tid,
        effective_tenant_path=path,
        db_shard_key=str(claims.get("db_shard_key") or "shard_01"),
        perm_version=int(claims.get("perm_version") or 1),
        trace_id=str(claims.get("trace_id") or uuid.uuid4().hex),
        allow_subtree_read=bool(claims.get("allow_subtree_read", False)),
    )


def install_service_auth(
    app: FastAPI,
    *,
    exempt_paths: Iterable[str] = (),
    exempt_prefixes: Iterable[str] = (),
    exempt_regexes: Iterable[str] = (),
    ingest_key_prefixes: Iterable[str] = (),
    enforce: bool | None = None,
    revocation_store: RevocationStore | None = None,
) -> None:
    """给 FastAPI 微服务挂载零信任鉴权与实时吊销中间件。"""
    all_exempt_paths = DEFAULT_EXEMPT_PATHS | set(exempt_paths)
    prefix_tuple = tuple(exempt_prefixes)
    compiled_regexes = tuple(re.compile(p) for p in exempt_regexes)
    ingest_prefixes = tuple(ingest_key_prefixes)
    rev_store = revocation_store

    @app.middleware("http")
    async def _zero_trust_auth_middleware(request: Request, call_next):
        if request.method == "OPTIONS":
            return await call_next(request)

        path = request.url.path
        if (
            path in all_exempt_paths
            or (prefix_tuple and path.startswith(prefix_tuple))
            or any(rx.match(path) for rx in compiled_regexes)
        ):
            return await call_next(request)

        must_enforce = enforce if enforce is not None else service_auth_required()

        # Machine-to-machine ingest key support (e.g. IoT HTTP edge gateways)
        if ingest_prefixes and path.startswith(ingest_prefixes):
            expected_key = os.getenv("IOT_INGEST_API_KEY", "").strip()
            provided_key = request.headers.get("X-IoT-Ingest-Key", "").strip()
            if expected_key and provided_key and provided_key == expected_key:
                return await call_next(request)

        internal_secret = os.getenv(
            "INTERNAL_AUTH_SECRET",
            os.getenv("IAM_INTERNAL_CONTEXT_SECRET", "dev-internal-context-hmac-secret-32bytes"),
        )
        jwt_secret = os.getenv("JWT_SECRET", "dev-iam-jwt-secret-change-in-production-32bytes")
        jwt_issuer = os.getenv("JWT_ISSUER", "ehs-iam-service")

        ctx: TenantContext | None = None
        signed = request.headers.get(INTERNAL_CONTEXT_HEADER)
        if signed:
            try:
                ctx = verify_internal_context(signed, internal_secret)
            except Exception as exc:
                return JSONResponse(status_code=401, content={"detail": f"Invalid internal context: {exc}"})
        else:
            auth = request.headers.get("Authorization", "")
            if auth.lower().startswith("bearer "):
                token = auth[7:].strip()
                last_err: Exception | None = None
                for candidate_iss in dict.fromkeys([jwt_issuer, "ehs-iam-service", "ehs-iam"]):
                    try:
                        claims = verify_access_token(
                            token,
                            TokenConfig(secret_key=jwt_secret, issuer=candidate_iss),
                        )
                        ctx = _build_ctx_from_claims(claims)
                        last_err = None
                        break
                    except TokenError as exc:
                        last_err = exc
                if last_err is not None:
                    return JSONResponse(status_code=401, content={"detail": str(last_err)})
                active_rev = rev_store or get_revocation_store()
                revoked, reason = await active_rev.is_token_revoked(claims)
                if revoked:
                    return JSONResponse(status_code=401, content={"detail": reason})

        if ctx is None:
            if must_enforce:
                return JSONResponse(
                    status_code=401,
                    content={"detail": "Authentication required: provide Authorization Bearer token or signed X-Internal-Context."},
                )
            return await call_next(request)

        request.state.tenant_context = ctx
        with tenant_context_scope(ctx):
            return await call_next(request)
