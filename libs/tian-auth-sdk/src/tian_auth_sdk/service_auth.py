"""Tian 微服务可复用的零信任 JWT / HMAC 内部上下文鉴权中间件。

鉴权开关默认 fail-closed：SERVICE_AUTH_REQUIRED 未设置时视为开启，
只有显式设为 false/0/no/off 才关闭（本地开发与存量测试的 opt-out）。
漏配环境变量绝不能让全部端点匿名放行。

密钥同样 fail-closed：仓库公开的开发默认密钥只允许在显式设置
TIAN_ALLOW_DEV_SECRETS=true 的本地开发环境使用；漏配、占位符或
已知开发密钥在真实部署中一律在启动期拒绝，避免攻击者用公开
密钥伪造 JWT 或内部上下文。
"""

from __future__ import annotations

import os
import re
import uuid
from collections.abc import Iterable

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

from tian_auth_sdk.context import ActorType, TenantContext, tenant_context_scope
from tian_auth_sdk.pep import INTERNAL_CONTEXT_HEADER
from tian_auth_sdk.revocation import RevocationStore, get_revocation_store
from tian_auth_sdk.rls import system_bypass_scope
from tian_auth_sdk.token import (
    TokenConfig,
    TokenError,
    verify_access_token,
    verify_internal_context,
)

DEFAULT_EXEMPT_PATHS = frozenset({"/healthz", "/readyz", "/metrics", "/openapi.json", "/docs", "/redoc"})

_AUTH_DISABLED_VALUES = frozenset({"0", "false", "no", "off"})
_DEV_SECRETS_ALLOWED_VALUES = frozenset({"1", "true", "yes", "on"})

# 仓库历史上公开过的开发默认密钥：任何人都能从源码读到，绝不能
# 在共享/生产环境作为真实密钥使用。保留清单是为了在启动期识别
# 并拒绝，而不是继续把它们当作回退默认值。
KNOWN_DEV_SECRETS = frozenset(
    {
        "dev-iam-jwt-secret-change-in-production-32bytes",
        "dev-internal-context-hmac-secret-32bytes",
        "dev-blind-index-hmac-secret-32bytes",
        "dev-openapi-oauth-jwt-secret-32bytes!",
        "tian-iot-ingest-dev-key",
    }
)
# 仅本地开发 opt-in 时使用的回退值，与 IAMSettings 的默认值保持一致，
# 保证 dev_server 等本地启动方式在显式声明后仍可直接跑通。
DEV_JWT_SECRET = "dev-iam-jwt-secret-change-in-production-32bytes"
DEV_INTERNAL_SECRET = "dev-internal-context-hmac-secret-32bytes"
_PLACEHOLDER_PREFIXES = ("change_me", "change-me", "replace_with", "replace-with", "placeholder")


def dev_secrets_allowed() -> bool:
    """是否显式声明了本地开发环境、允许使用公开开发默认密钥。

    默认不允许；只有 TIAN_ALLOW_DEV_SECRETS 显式设为 true/1/yes/on
    才放行。该开关只能用于本机开发，共享/生产环境绝不能设置。
    """
    return os.getenv("TIAN_ALLOW_DEV_SECRETS", "").strip().lower() in _DEV_SECRETS_ALLOWED_VALUES


def is_weak_secret(value: str | None) -> bool:
    """判断密钥是否为空、已知开发默认值或未替换的占位符。"""
    candidate = (value or "").strip()
    if not candidate or candidate in KNOWN_DEV_SECRETS:
        return True
    return candidate.lower().startswith(_PLACEHOLDER_PREFIXES)


def assert_strong_secret(name: str, value: str | None) -> str:
    """校验单个密钥：弱密钥且未声明本地开发时在启动期直接拒绝。

    返回原值便于链式赋值；本地开发 opt-in 时原样放行（包括空值
    回退场景由调用方处理）。
    """
    if is_weak_secret(value) and not dev_secrets_allowed():
        raise RuntimeError(
            f"密钥 {name} 未配置或仍是公开的开发默认值/占位符，拒绝启动："
            "请通过环境变量注入强随机密钥；仅本机开发可显式设置 "
            "TIAN_ALLOW_DEV_SECRETS=true。"
        )
    return value or ""


def resolve_jwt_secret() -> str:
    """解析 JWT 密钥：环境变量优先，本地开发 opt-in 时才回退开发值。"""
    raw = os.getenv("JWT_SECRET", "").strip() or os.getenv("IAM_JWT_SECRET", "").strip()
    if raw:
        return assert_strong_secret("JWT_SECRET", raw)
    if dev_secrets_allowed():
        return DEV_JWT_SECRET
    return assert_strong_secret("JWT_SECRET", raw)


def resolve_internal_secret() -> str:
    """解析内部上下文 HMAC 密钥，口径与 resolve_jwt_secret 一致。"""
    raw = (
        os.getenv("INTERNAL_AUTH_SECRET", "").strip()
        or os.getenv("TIAN_INTERNAL_SECRET", "").strip()
        or os.getenv("IAM_INTERNAL_CONTEXT_SECRET", "").strip()
    )
    if raw:
        return assert_strong_secret("INTERNAL_AUTH_SECRET", raw)
    if dev_secrets_allowed():
        return DEV_INTERNAL_SECRET
    return assert_strong_secret("INTERNAL_AUTH_SECRET", raw)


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
    ingest_key_regexes: Iterable[str] = (),
    enforce: bool | None = None,
    revocation_store: RevocationStore | None = None,
    jwt_secret: str | None = None,
    internal_secret: str | None = None,
    jwt_issuer: str | None = None,
) -> None:
    """给 FastAPI 微服务挂载零信任鉴权与实时吊销中间件。

    鉴权开启时在安装期（即服务启动期）校验 JWT 与内部上下文密钥：
    漏配、占位符或已知开发密钥直接拒绝启动，而不是带着可伪造的
    密钥对外提供服务。显式 enforce=False 的本地调试不校验。

    jwt_secret / internal_secret / jwt_issuer 为签发方注入的显式
    配置：IAM 以 settings 对象签发令牌时必须把同一份密钥传进来，
    否则中间件只认环境变量、与签发口径分叉，合法令牌也会验签
    失败。未注入的下游服务仍按环境变量解析。
    """
    if enforce is None:
        must_enforce_at_install = service_auth_required()
    else:
        must_enforce_at_install = enforce
    if must_enforce_at_install:
        if jwt_secret is not None:
            assert_strong_secret("JWT_SECRET/IAM_JWT_SECRET", jwt_secret)
        else:
            resolve_jwt_secret()
        if internal_secret is not None:
            assert_strong_secret("INTERNAL_AUTH_SECRET", internal_secret)
        else:
            resolve_internal_secret()
        if ingest_key_prefixes or ingest_key_regexes:
            # IoT 接入密钥同理：配置了接入端点就必须有真实密钥，
            # 已知开发值等于把接入端点公开给任何人。
            assert_strong_secret("IOT_INGEST_API_KEY", os.getenv("IOT_INGEST_API_KEY", ""))
    all_exempt_paths = DEFAULT_EXEMPT_PATHS | set(exempt_paths)
    prefix_tuple = tuple(exempt_prefixes)
    compiled_regexes = tuple(re.compile(p) for p in exempt_regexes)
    ingest_prefixes = tuple(ingest_key_prefixes)
    ingest_regexes = tuple(re.compile(p) for p in ingest_key_regexes)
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
            # 豁免路径（登录/刷新/OIDC/签名文件下载等）无已验证 ctx
            # 却必须查库，显式进入系统 bypass 作用域；身份与归属仍由
            # 处理器自身校验（口令/刷新令牌/签名 URL），RLS 不再靠
            # GUC 未设置时默认放行。
            with system_bypass_scope():
                return await call_next(request)

        must_enforce = enforce if enforce is not None else service_auth_required()

        # Machine-to-machine ingest key support (e.g. IoT HTTP edge gateways)
        if (ingest_prefixes and path.startswith(ingest_prefixes)) or any(
            rx.match(path) for rx in ingest_regexes
        ):
            expected_key = os.getenv("IOT_INGEST_API_KEY", "").strip()
            provided_key = request.headers.get("X-IoT-Ingest-Key", "").strip()
            if expected_key and provided_key and provided_key == expected_key:
                # 机器接入密钥已验证的系统路径，无用户 ctx，显式 bypass；
                # 标记供处理器区分「系统接入」与「鉴权关闭的本地开发」，
                # 处理器据此决定是否可代任意租户执行，绝不信任租户头。
                request.state.ingest_key_authenticated = True
                with system_bypass_scope():
                    return await call_next(request)

        # 不再回退到公开开发密钥：未配置时为空串，伪造令牌必然验签失败；
        # 只有显式本地开发 opt-in 才使用开发默认值。签发方显式注入的
        # 密钥优先，保证签发与验签同一口径。
        effective_internal_secret = internal_secret if internal_secret is not None else (
            os.getenv("INTERNAL_AUTH_SECRET", "").strip()
            or os.getenv("TIAN_INTERNAL_SECRET", "").strip()
            or os.getenv("IAM_INTERNAL_CONTEXT_SECRET", "").strip()
            or (DEV_INTERNAL_SECRET if dev_secrets_allowed() else "")
        )
        effective_jwt_secret = jwt_secret if jwt_secret is not None else (
            os.getenv("JWT_SECRET", "").strip()
            or os.getenv("IAM_JWT_SECRET", "").strip()
            or (DEV_JWT_SECRET if dev_secrets_allowed() else "")
        )
        effective_jwt_issuer = jwt_issuer or os.getenv("JWT_ISSUER", "ehs-iam-service")

        ctx: TenantContext | None = None
        signed = request.headers.get(INTERNAL_CONTEXT_HEADER)
        if signed:
            try:
                ctx = verify_internal_context(signed, effective_internal_secret)
            except Exception as exc:
                return JSONResponse(status_code=401, content={"detail": f"Invalid internal context: {exc}"})
        else:
            auth = request.headers.get("Authorization", "")
            if auth.lower().startswith("bearer "):
                token = auth[7:].strip()
                last_err: Exception | None = None
                for candidate_iss in dict.fromkeys([effective_jwt_issuer, "ehs-iam-service", "ehs-iam"]):
                    try:
                        claims = verify_access_token(
                            token,
                            TokenConfig(secret_key=effective_jwt_secret, issuer=candidate_iss),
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


def enforce_ctx_identity(
    request: Request,
    *,
    tenant_id: str | None = None,
    root_tenant_id: str | None = None,
    user_id: str | None = None,
) -> TenantContext | None:
    """下游服务身份校验：租户与用户只认中间件注入的签名 ctx。

    请求体/查询参数里声称的 tenant_id、root_tenant_id、user_id
    （reporter/initiator/actor/assignee 等）仅作一致性核对，与 ctx
    不一致一律 403，杜绝低权限账号跨集团操作或冒充他人。SYSTEM
    上下文是服务间系统调用，可代任意租户执行，不做一致性核对。

    返回 ctx 供调用方覆盖请求体字段；无 ctx 且显式关闭鉴权
    （本地开发 opt-out）时返回 None，调用方回退请求体声称值；
    鉴权开启却无 ctx（中间件被绕过）直接 401，fail-closed。
    """
    ctx: TenantContext | None = getattr(request.state, "tenant_context", None)
    if ctx is None:
        if service_auth_required():
            raise HTTPException(
                status_code=401,
                detail="缺少已验证的租户上下文，拒绝执行。",
            )
        return None
    if ctx.actor_type == ActorType.SYSTEM:
        return ctx
    if tenant_id and tenant_id not in (ctx.effective_tenant_id, ctx.actor_tenant_id):
        raise HTTPException(
            status_code=403,
            detail="请求声称的租户与已验证上下文不一致，拒绝跨租户操作。",
        )
    if root_tenant_id and root_tenant_id != ctx.root_tenant_id:
        raise HTTPException(
            status_code=403,
            detail="请求声称的集团与已验证上下文不一致，拒绝跨集团操作。",
        )
    if user_id and user_id != ctx.user_id:
        raise HTTPException(
            status_code=403,
            detail="请求声称的用户与已验证上下文不一致，拒绝冒充他人。",
        )
    return ctx


def require_system_ctx(request: Request) -> TenantContext | None:
    """跨租户系统任务（如 SLA 升级）只认 SYSTEM 上下文。

    鉴权开启时普通登录用户一律 403；显式关闭鉴权的本地开发
    返回 None 保持兼容。
    """
    ctx: TenantContext | None = getattr(request.state, "tenant_context", None)
    if ctx is None:
        if service_auth_required():
            raise HTTPException(
                status_code=401,
                detail="缺少已验证的租户上下文，拒绝执行。",
            )
        return None
    if ctx.actor_type != ActorType.SYSTEM:
        raise HTTPException(
            status_code=403,
            detail="该操作为跨租户系统任务，仅系统上下文可执行。",
        )
    return ctx
