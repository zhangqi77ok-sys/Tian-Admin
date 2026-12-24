"""Smoke tests verifying all v2 production ASGI entrypoints & metrics/health probes."""

from __future__ import annotations

import httpx
from ai_service.asgi import app as ai_asgi_app
from scheduler_service.asgi import app as scheduler_asgi_app


async def test_v2_asgi_entrypoints_serve_healthz_readyz_and_metrics() -> None:
    for app, expected_service in [
        (scheduler_asgi_app, "scheduler-service"),
        (ai_asgi_app, "ai-service"),
    ]:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as cli:
            hz = await cli.get("/healthz")
            assert hz.status_code == 200
            assert hz.json()["service"] == expected_service

            rz = await cli.get("/readyz")
            assert rz.status_code == 200
            assert rz.json()["status"] == "ready"

            mt = await cli.get("/metrics")
            assert mt.status_code == 200
            assert "tian_http_requests_total" in mt.text
