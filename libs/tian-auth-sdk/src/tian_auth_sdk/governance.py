"""Service governance middleware: Prometheus RED metrics + Valkey distributed Idempotency-Key."""

from __future__ import annotations

import json
import os
import time
from collections import defaultdict
from typing import Any

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse, PlainTextResponse

_MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH"})


def _normalize_route_label(request: Request) -> str:
    route = request.scope.get("route")
    path = getattr(route, "path", None)
    if isinstance(path, str):
        return path
    return request.url.path


def install_service_governance(app: FastAPI, *, service_name: str) -> None:
    """Attach Prometheus RED `/metrics` endpoint and Valkey-backed `Idempotency-Key` middleware."""
    req_counts: dict[tuple[str, str, int], int] = defaultdict(int)
    err_counts: dict[tuple[str, str, int], int] = defaultdict(int)
    dur_sums: dict[tuple[str, str], float] = defaultdict(float)
    dur_counts: dict[tuple[str, str], int] = defaultdict(int)
    inflight = {"value": 0}

    valkey_url = os.getenv("VALKEY_URL", "").strip()
    valkey_client: Any = None
    if valkey_url:
        try:
            import redis.asyncio as aioredis

            valkey_client = aioredis.from_url(valkey_url, decode_responses=True, socket_connect_timeout=1.0)
        except Exception:
            valkey_client = None

    local_idem: dict[str, tuple[float, int, str]] = {}

    @app.middleware("http")
    async def _governance_middleware(request: Request, call_next):
        if request.url.path in ("/metrics", "/healthz", "/readyz"):
            return await call_next(request)

        # 1. Distributed Idempotency-Key guard on mutating requests
        idem_key = request.headers.get("Idempotency-Key", "").strip()
        redis_key = f"tian:idem:{service_name}:{request.method}:{request.url.path}:{idem_key}" if idem_key else ""
        claimed_idem = False
        if idem_key and request.method in _MUTATING_METHODS:
            if valkey_client is not None:
                try:
                    existing = await valkey_client.get(redis_key)
                    if existing == "__IN_PROGRESS__":
                        return JSONResponse(
                            status_code=409,
                            content={"code": "IDEMPOTENCY_IN_PROGRESS", "detail": "Request with this Idempotency-Key is in progress."},
                        )
                    if existing:
                        cached = json.loads(existing)
                        return Response(
                            content=cached["body"],
                            status_code=int(cached["status"]),
                            media_type="application/json",
                            headers={"X-Idempotent-Replay": "true"},
                        )
                    acquired = await valkey_client.set(redis_key, "__IN_PROGRESS__", nx=True, ex=60)
                    if not acquired:
                        return JSONResponse(
                            status_code=409,
                            content={"code": "IDEMPOTENCY_IN_PROGRESS", "detail": "Concurrent duplicate request blocked."},
                        )
                    claimed_idem = True
                except Exception:
                    pass
            else:
                now_m = time.monotonic()
                entry = local_idem.get(redis_key)
                if entry is not None and entry[0] > now_m:
                    return Response(
                        content=entry[2],
                        status_code=entry[1],
                        media_type="application/json",
                        headers={"X-Idempotent-Replay": "true"},
                    )

        # 2. RED Metrics instrumentation
        inflight["value"] += 1
        t0 = time.perf_counter()
        status_code = 500
        try:
            response = await call_next(request)
            status_code = response.status_code

            if idem_key and request.method in _MUTATING_METHODS and status_code < 500:
                body_bytes = b""
                if hasattr(response, "body_iterator"):
                    chunks = [chunk async for chunk in response.body_iterator]
                    body_bytes = b"".join(chunks)
                    response = Response(
                        content=body_bytes,
                        status_code=response.status_code,
                        headers=dict(response.headers),
                        media_type=response.media_type,
                    )
                elif hasattr(response, "body"):
                    body_bytes = bytes(response.body)

                body_text = body_bytes.decode("utf-8", errors="replace")
                if valkey_client is not None and claimed_idem:
                    try:
                        await valkey_client.set(
                            redis_key,
                            json.dumps({"status": status_code, "body": body_text}),
                            ex=300,
                        )
                    except Exception:
                        pass
                elif valkey_client is None:
                    local_idem[redis_key] = (time.monotonic() + 300.0, status_code, body_text)
            elif claimed_idem and valkey_client is not None:
                try:
                    await valkey_client.delete(redis_key)
                except Exception:
                    pass

            return response
        except Exception:
            if claimed_idem and valkey_client is not None:
                try:
                    await valkey_client.delete(redis_key)
                except Exception:
                    pass
            raise
        finally:
            dt = time.perf_counter() - t0
            inflight["value"] = max(0, inflight["value"] - 1)
            route_lbl = _normalize_route_label(request)
            method = request.method
            req_counts[(method, route_lbl, status_code)] += 1
            if status_code >= 400:
                err_counts[(method, route_lbl, status_code)] += 1
            dur_sums[(method, route_lbl)] += dt
            dur_counts[(method, route_lbl)] += 1

    @app.get("/metrics", include_in_schema=False)
    async def prometheus_metrics() -> PlainTextResponse:
        lines = [
            "# HELP tian_http_requests_total Total HTTP requests handled",
            "# TYPE tian_http_requests_total counter",
        ]
        for (method, route_lbl, code), cnt in sorted(req_counts.items()):
            lines.append(
                f'tian_http_requests_total{{service="{service_name}",method="{method}",route="{route_lbl}",status="{code}"}} {cnt}'
            )
        lines.extend([
            "# HELP tian_http_errors_total Total HTTP 4xx/5xx responses",
            "# TYPE tian_http_errors_total counter",
        ])
        for (method, route_lbl, code), cnt in sorted(err_counts.items()):
            lines.append(
                f'tian_http_errors_total{{service="{service_name}",method="{method}",route="{route_lbl}",status="{code}"}} {cnt}'
            )
        lines.extend([
            "# HELP tian_http_request_duration_seconds_sum Total HTTP request duration in seconds",
            "# TYPE tian_http_request_duration_seconds_sum counter",
        ])
        for (method, route_lbl), total_s in sorted(dur_sums.items()):
            lines.append(
                f'tian_http_request_duration_seconds_sum{{service="{service_name}",method="{method}",route="{route_lbl}"}} {total_s:.6f}'
            )
            lines.append(
                f'tian_http_request_duration_seconds_count{{service="{service_name}",method="{method}",route="{route_lbl}"}} {dur_counts[(method, route_lbl)]}'
            )
        lines.extend([
            "# HELP tian_http_inflight_requests Current in-flight HTTP requests",
            "# TYPE tian_http_inflight_requests gauge",
            f'tian_http_inflight_requests{{service="{service_name}"}} {inflight["value"]}',
        ])
        return PlainTextResponse("\n".join(lines) + "\n", media_type="text/plain; version=0.0.4")
