"""Observability: structlog JSON logging, ORJSONResponse, health/ready probes, and metrics."""

from __future__ import annotations

import logging
import re
import time
from collections import defaultdict
from collections.abc import Awaitable, Callable
from typing import Any

import orjson
import structlog
from fastapi import APIRouter, FastAPI, Request, Response
from fastapi.responses import JSONResponse
from tian_auth_sdk.context import get_tenant_context
from tian_auth_sdk.telemetry import get_current_span_id, get_current_trace_id


class FastORJSONResponse(JSONResponse):
    """High-throughput Rust-backed JSONResponse using orjson."""

    media_type = "application/json"

    def render(self, content: Any) -> bytes:
        return orjson.dumps(
            content,
            option=orjson.OPT_NON_STR_KEYS | orjson.OPT_SERIALIZE_NUMPY,
        )


def _inject_tenant_and_trace(
    logger: Any,
    method_name: str,
    event_dict: dict[str, Any],
) -> dict[str, Any]:
    ctx = get_tenant_context()
    if ctx is not None:
        event_dict.setdefault("tenant_id", ctx.effective_tenant_id)
        event_dict.setdefault("root_tenant_id", ctx.root_tenant_id)
        event_dict.setdefault("actor_id", ctx.user_id)
        event_dict.setdefault("actor_type", str(ctx.actor_type))
    trace_id = get_current_trace_id()
    if trace_id:
        event_dict.setdefault("trace_id", trace_id)
    span_id = get_current_span_id()
    if span_id:
        event_dict.setdefault("span_id", span_id)
    return event_dict


def configure_structured_logging(service_name: str, level: str = "INFO") -> None:
    """Configure structlog JSON output with automatic tenant_id & trace_id binding."""
    numeric_level = getattr(logging, level.upper(), logging.INFO)
    logging.basicConfig(level=numeric_level, format="%(message)s")
    logging.getLogger().setLevel(numeric_level)
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.stdlib.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            _inject_tenant_and_trace,
            structlog.processors.format_exc_info,
            structlog.processors.JSONRenderer(serializer=lambda obj, **kw: orjson.dumps(obj).decode("utf-8")),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(numeric_level),
        context_class=dict,
        logger_factory=structlog.PrintLoggerFactory(),
        cache_logger_on_first_use=False,
    )
    structlog.contextvars.bind_contextvars(service=service_name)


def set_runtime_log_level(level: str) -> str:
    """Hot-reload the active Python & structlog log level without restarting the process."""
    normalized = level.upper().strip()
    numeric_level = getattr(logging, normalized, None)
    if numeric_level is None:
        raise ValueError(f"Unsupported log level: {level!r}")
    logging.getLogger().setLevel(numeric_level)
    structlog.configure(wrapper_class=structlog.make_filtering_bound_logger(numeric_level))
    return normalized


_UUID_OR_ID_RE = re.compile(r"/[0-9a-fA-F]{8}-[0-9a-fA-F-]{27}|/\d+(?=/|$)")


def _normalize_metrics_path(path: str) -> str:
    return _UUID_OR_ID_RE.sub("/:id", path)[:120]


class ServiceMetricsRegistry:
    """Bounded in-process Prometheus exposition metrics registry (anti-cardinality OOM)."""

    MAX_SERIES = 2000

    def __init__(self, service_name: str) -> None:
        self.service_name = service_name
        self._requests_total: dict[tuple[str, str, int, str], int] = defaultdict(int)
        self._request_duration_sum: dict[tuple[str, str], float] = defaultdict(float)
        self._request_duration_count: dict[tuple[str, str], int] = defaultdict(int)
        self._custom_counters: dict[str, int] = defaultdict(int)

    def record_http(
        self, method: str, path: str, status_code: int, duration_sec: float, tenant_id: str = "anon"
    ) -> None:
        norm_path = _normalize_metrics_path(path)
        key = (method, norm_path, status_code, tenant_id)
        if key in self._requests_total or len(self._requests_total) < self.MAX_SERIES:
            self._requests_total[key] += 1
        dkey = (method, norm_path)
        if dkey in self._request_duration_sum or len(self._request_duration_sum) < self.MAX_SERIES:
            self._request_duration_sum[dkey] += duration_sec
            self._request_duration_count[dkey] += 1

    def inc(self, metric_name: str, amount: int = 1) -> None:
        self._custom_counters[metric_name] += amount

    def render_prometheus(self) -> str:
        lines: list[str] = [
            "# HELP tian_http_requests_total Total HTTP requests handled by service",
            "# TYPE tian_http_requests_total counter",
        ]
        for (method, path, status_code, tenant_id), count in sorted(self._requests_total.items()):
            lines.append(
                f'tian_http_requests_total{{service="{self.service_name}",method="{method}",'
                f'path="{path}",status="{status_code}",tenant_id="{tenant_id}"}} {count}'
            )
        lines.append("# HELP tian_http_request_duration_seconds_sum Sum of HTTP request latencies")
        lines.append("# TYPE tian_http_request_duration_seconds_sum counter")
        for (method, path), total in sorted(self._request_duration_sum.items()):
            lines.append(
                f'tian_http_request_duration_seconds_sum{{service="{self.service_name}",'
                f'method="{method}",path="{path}"}} {total:.6f}'
            )
        for name, val in sorted(self._custom_counters.items()):
            lines.append(f'{name}{{service="{self.service_name}"}} {val}')
        return "\n".join(lines) + "\n"


ReadinessCheck = Callable[[], Awaitable[bool]]


def attach_kernel_probes(
    app: FastAPI,
    *,
    service_name: str,
    readiness_checks: dict[str, ReadinessCheck] | None = None,
) -> ServiceMetricsRegistry:
    """Attach /healthz, /readyz, /metrics, and HTTP timing middleware to any FastAPI service."""
    metrics = ServiceMetricsRegistry(service_name)
    checks = dict(readiness_checks or {})

    @app.middleware("http")
    async def _metrics_middleware(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        start = time.perf_counter()
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("Cache-Control", "no-store")
        elapsed = time.perf_counter() - start
        ctx = get_tenant_context()
        tid = ctx.effective_tenant_id if ctx else "anon"
        metrics.record_http(request.method, request.url.path, response.status_code, elapsed, tid)
        return response

    router = APIRouter(tags=["observability"])

    @router.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok", "service": service_name}

    @router.get("/readyz")
    async def readyz(response: Response) -> dict[str, Any]:
        results: dict[str, bool] = {}
        all_ok = True
        for name, fn in checks.items():
            try:
                ok = bool(await fn())
            except Exception:
                ok = False
            results[name] = ok
            if not ok:
                all_ok = False
        if not all_ok:
            response.status_code = 503
        return {"status": "ready" if all_ok else "not_ready", "service": service_name, "checks": results}

    @router.get("/metrics")
    async def prometheus_metrics() -> Response:
        return Response(
            content=metrics.render_prometheus(), media_type="text/plain; version=0.0.4; charset=utf-8"
        )

    app.include_router(router)
    app.state.metrics = metrics
    from tian_kernel.idempotency import attach_idempotency_middleware

    attach_idempotency_middleware(app)
    return metrics
