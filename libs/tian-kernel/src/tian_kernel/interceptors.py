"""Microkernel interceptors: allowlist, tenant rate limit, body guard, sanitizer, & audit."""

from __future__ import annotations

import time
import uuid
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
from tian_auth_sdk.context import TenantContext, get_tenant_context, tenant_context_scope
from tian_auth_sdk.pep import INTERNAL_CONTEXT_HEADER
from tian_auth_sdk.telemetry import get_current_trace_id
from tian_auth_sdk.token import TokenError, verify_internal_context
from tian_contracts.events import DomainEventEnvelope

from tian_kernel.authz import AuthzViolationError
from tian_kernel.config_center import ConfigValidationError
from tian_kernel.http_client import ServiceCallError
from tian_kernel.messaging import EventBroker

DEFAULT_PUBLIC_PATHS: frozenset[str] = frozenset(
    {
        "/healthz",
        "/readyz",
        "/metrics",
        "/docs",
        "/openapi.json",
        "/redoc",
        "/api/v1/auth/login",
        "/api/v1/auth/refresh",
        "/api/v1/platform/open-apps/oauth/token",
    }
)


class RouteAllowlist:
    """3-layer route allowlist: built-in public paths + service custom + hot-reloadable dynamic paths."""

    def __init__(
        self,
        *,
        public_paths: set[str] | None = None,
        public_prefixes: tuple[str, ...] = ("/api/v1/auth/oidc/",),
    ) -> None:
        self._builtin_paths: set[str] = set(DEFAULT_PUBLIC_PATHS)
        self._service_paths: set[str] = set(public_paths or set())
        self._service_prefixes: list[str] = list(public_prefixes)
        self._dynamic_paths: set[str] = set()
        self._dynamic_prefixes: list[str] = []

    def set_dynamic(self, *, paths: list[str] | None = None, prefixes: list[str] | None = None) -> None:
        if paths is not None:
            cleaned_paths: set[str] = set()
            for p in paths:
                s = p.strip()
                if not s:
                    continue
                if not s.startswith("/") or s == "/" or ".." in s:
                    raise ValueError(f"Unsafe dynamic allowlist path rejected: {p!r}")
                cleaned_paths.add(s)
            self._dynamic_paths = cleaned_paths
        if prefixes is not None:
            cleaned_prefixes: list[str] = []
            for p in prefixes:
                s = p.strip()
                if not s:
                    continue
                # Reject root '/' or overly broad prefixes that would disable auth globally
                if not s.startswith("/") or s.strip("/") == "" or ".." in s:
                    raise ValueError(f"Unsafe dynamic allowlist prefix rejected: {p!r}")
                cleaned_prefixes.append(s)
            self._dynamic_prefixes = cleaned_prefixes

    def is_public(self, path: str) -> bool:
        if path in self._builtin_paths or path in self._service_paths or path in self._dynamic_paths:
            return True
        for pref in (*self._service_prefixes, *self._dynamic_prefixes):
            if path.startswith(pref):
                return True
        return False

    def snapshot(self) -> dict[str, list[str]]:
        return {
            "builtin_paths": sorted(self._builtin_paths),
            "service_paths": sorted(self._service_paths),
            "dynamic_paths": sorted(self._dynamic_paths),
            "dynamic_prefixes": list(self._dynamic_prefixes),
        }


@dataclass
class _TokenBucket:
    capacity: float
    tokens: float
    refill_per_sec: float
    last_ts: float


class TenantRateLimiter:
    """Per-tenant token-bucket rate limiter with hot-reloadable RPM overrides."""

    def __init__(self, *, default_rpm: int = 1200) -> None:
        self.default_rpm = default_rpm
        self._overrides: dict[str, int] = {}
        self._buckets: dict[str, _TokenBucket] = {}

    def set_tenant_rpm(self, tenant_id: str, rpm: int) -> None:
        if rpm < 1:
            raise ValueError("rpm must be >= 1")
        self._overrides[tenant_id] = rpm
        self._buckets.pop(tenant_id, None)

    def remove_tenant_rpm(self, tenant_id: str) -> None:
        self._overrides.pop(tenant_id, None)
        self._buckets.pop(tenant_id, None)

    def list_overrides(self) -> dict[str, int]:
        return dict(self._overrides)

    def check(self, tenant_id: str) -> tuple[bool, int]:
        """Consume 1 token; returns (allowed, retry_after_seconds)."""
        rpm = self._overrides.get(tenant_id, self.default_rpm)
        now = time.monotonic()
        bucket = self._buckets.get(tenant_id)
        if bucket is None:
            bucket = _TokenBucket(
                capacity=float(rpm),
                tokens=float(rpm),
                refill_per_sec=rpm / 60.0,
                last_ts=now,
            )
            self._buckets[tenant_id] = bucket
        else:
            elapsed = max(0.0, now - bucket.last_ts)
            bucket.tokens = min(bucket.capacity, bucket.tokens + elapsed * bucket.refill_per_sec)
            bucket.last_ts = now

        if bucket.tokens >= 1.0:
            bucket.tokens -= 1.0
            return True, 0
        wait = max(1, int((1.0 - bucket.tokens) / max(bucket.refill_per_sec, 0.01)) + 1)
        return False, wait


@dataclass
class WriteAuditEntry:
    """Recorded mutating HTTP request audit entry."""

    tenant_id: str
    actor_id: str
    method: str
    path: str
    status_code: int
    duration_ms: float
    trace_id: str | None = None
    occurred_at: datetime = field(default_factory=lambda: datetime.now(UTC))


def install_kernel_interceptors(
    app: FastAPI,
    *,
    service_name: str,
    allowlist: RouteAllowlist | None = None,
    rate_limiter: TenantRateLimiter | None = None,
    broker: EventBroker | None = None,
    internal_auth_secret: str = "dev-internal-context-hmac-secret-32bytes",
    enforce_tenant_context: bool = False,
    max_body_bytes: int = 2 * 1024 * 1024,
    upload_path_prefixes: tuple[str, ...] = ("/api/v1/iot/plugins/upload", "/api/v1/storage/"),
) -> dict[str, Any]:
    """Install the complete microkernel interceptor chain onto a FastAPI service in one call."""
    al = allowlist or RouteAllowlist()
    rl = rate_limiter or TenantRateLimiter()
    audit_log: deque[WriteAuditEntry] = deque(maxlen=2000)

    app.state.allowlist = al
    app.state.rate_limiter = rl
    app.state.write_audit_log = audit_log

    @app.middleware("http")
    async def _kernel_interceptor_chain(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        path = request.url.path
        method = request.method.upper()
        start = time.perf_counter()

        # 1. Body size guard (anti-OOM) before deserialization
        if method in {"POST", "PUT", "PATCH"} and not path.startswith(upload_path_prefixes):
            cl = request.headers.get("content-length")
            if cl and cl.isdigit() and int(cl) > max_body_bytes:
                return JSONResponse(
                    status_code=413,
                    content={
                        "detail": f"Request payload exceeds {max_body_bytes} bytes limit.",
                        "code": "PAYLOAD_TOO_LARGE",
                    },
                )

        # 2. Allowlist & TenantContext binding
        is_public = al.is_public(path) or method == "OPTIONS"
        bound_ctx: TenantContext | None = get_tenant_context()

        if bound_ctx is None:
            signed_hdr = request.headers.get(INTERNAL_CONTEXT_HEADER)
            if signed_hdr:
                try:
                    bound_ctx = verify_internal_context(signed_hdr, internal_auth_secret)
                except TokenError:
                    return JSONResponse(
                        status_code=401,
                        content={
                            "detail": "Invalid X-Internal-Context signature.",
                            "code": "INVALID_INTERNAL_CONTEXT",
                        },
                    )
            elif request.headers.get("X-Tenant-Id"):
                tid = request.headers["X-Tenant-Id"].strip()
                uid = request.headers.get("X-Actor-Id", "anon").strip() or "anon"
                bound_ctx = TenantContext(
                    user_id=uid,
                    actor_tenant_id=tid,
                    effective_tenant_id=tid,
                    root_tenant_id=tid,
                    effective_tenant_path=f"/{tid}/",
                    db_shard_key="default",
                    perm_version=1,
                    trace_id=get_current_trace_id() or uuid.uuid4().hex,
                )

        if enforce_tenant_context and not is_public and bound_ctx is None:
            return JSONResponse(
                status_code=401,
                content={"detail": "Authentication / TenantContext required.", "code": "AUTH_REQUIRED"},
            )

        # 3. Per-tenant token-bucket rate limiter
        if not is_public:
            rl_tenant = bound_ctx.effective_tenant_id if bound_ctx else request.headers.get("X-Tenant-Id")
            if rl_tenant:
                allowed, retry_after = rl.check(rl_tenant)
                if not allowed:
                    return JSONResponse(
                        status_code=429,
                        headers={"Retry-After": str(retry_after)},
                        content={
                            "detail": f"Tenant rate limit exceeded. Retry after {retry_after}s.",
                            "code": "TENANT_RATE_LIMITED",
                        },
                    )

        # 4. Execute route with bound TenantContext + Exception Sanitizer
        try:
            with tenant_context_scope(bound_ctx):
                response = await call_next(request)
        except AuthzViolationError as exc:
            response = JSONResponse(status_code=403, content={"detail": exc.reason, "code": exc.code})
        except ConfigValidationError as exc:
            response = JSONResponse(status_code=422, content={"detail": str(exc), "code": "CONFIG_INVALID"})
        except ServiceCallError as exc:
            response = JSONResponse(
                status_code=502,
                content={"detail": f"Upstream service {exc.service_name} failed.", "code": "UPSTREAM_ERROR"},
            )
        except Exception:
            # Never leak internal SQL, paths, or stack traces to callers
            response = JSONResponse(
                status_code=500,
                content={
                    "detail": "Internal server error.",
                    "code": "INTERNAL_ERROR",
                    "trace_id": get_current_trace_id(),
                },
            )

        # 5. Automatic write audit trail for mutating requests
        if method in {"POST", "PUT", "PATCH", "DELETE"} and not is_public:
            elapsed_ms = round((time.perf_counter() - start) * 1000.0, 2)
            entry = WriteAuditEntry(
                tenant_id=bound_ctx.effective_tenant_id if bound_ctx else "global",
                actor_id=bound_ctx.user_id if bound_ctx else "anon",
                method=method,
                path=path,
                status_code=response.status_code,
                duration_ms=elapsed_ms,
                trace_id=get_current_trace_id(),
            )
            audit_log.append(entry)
            if broker is not None:
                await broker.publish(
                    DomainEventEnvelope(
                        subject="tian.audit.http.write",
                        root_tenant_id=entry.tenant_id,
                        tenant_id=entry.tenant_id,
                        actor_id=entry.actor_id,
                        source_service=service_name,
                        payload={
                            "method": entry.method,
                            "path": entry.path,
                            "status_code": entry.status_code,
                            "duration_ms": entry.duration_ms,
                        },
                        trace_id=entry.trace_id,
                    )
                )

        return response

    return {"allowlist": al, "rate_limiter": rl, "audit_log": audit_log}
