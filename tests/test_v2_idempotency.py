"""Tests for HTTP Idempotency-Key middleware (replay, 422 mismatch, 409 lock, 5xx release)."""

from __future__ import annotations

import asyncio

import httpx
from fastapi import FastAPI, Request, Response
from form_service.main import create_form_app
from form_service.models import FormBase
from sqlalchemy.ext.asyncio import create_async_engine
from tian_kernel.http_client import BaseServiceClient
from tian_kernel.idempotency import (
    IDEMPOTENCY_KEY_HEADER,
    IDEMPOTENCY_REPLAYED_HEADER,
    attach_idempotency_middleware,
)


async def test_form_service_idempotent_post_replays_and_prevents_duplicate_records() -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(FormBase.metadata.create_all)

    app = create_form_app(engine=engine)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://form") as cli:
        await cli.post(
            "/api/v1/forms/definitions",
            json={
                "tenant_id": "t_1",
                "form_key": "leave",
                "title": "请假单",
                "json_schema": {"type": "object"},
            },
        )

        payload = {
            "tenant_id": "t_1",
            "form_key": "leave",
            "title": "年假申请",
            "reporter_id": "u_1",
            "form_data": {"days": 2},
        }
        headers = {IDEMPOTENCY_KEY_HEADER: "submit-leave-001", "X-Tenant-Id": "t_1", "X-Actor-Id": "u_1"}

        # 1st POST creates the record
        r1 = await cli.post("/api/v1/forms/records", json=payload, headers=headers)
        assert r1.status_code == 201
        assert r1.headers.get(IDEMPOTENCY_REPLAYED_HEADER) == "false"

        # 2nd POST with same Idempotency-Key replays cached response (zero duplicate DB rows!)
        r2 = await cli.post("/api/v1/forms/records", json=payload, headers=headers)
        assert r2.status_code == 201
        assert r2.headers.get(IDEMPOTENCY_REPLAYED_HEADER) == "true"
        assert r2.json()["id"] == r1.json()["id"]
        assert r2.json()["record_no"] == r1.json()["record_no"]

        # Verify DB has strictly 1 record
        listed = (await cli.get("/api/v1/forms/records", params={"tenant_id": "t_1"})).json()
        assert listed["total"] == 1

        # 3rd POST reusing same key with DIFFERENT payload -> 422 payload mismatch
        bad = await cli.post(
            "/api/v1/forms/records",
            json={**payload, "title": "篡改标题"},
            headers=headers,
        )
        assert bad.status_code == 422
        assert bad.json()["code"] == "IDEMPOTENCY_KEY_PAYLOAD_MISMATCH"

        # Cross-tenant isolation: t_2 using the exact same Idempotency-Key does NOT collide!
        await cli.post(
            "/api/v1/forms/definitions",
            json={
                "tenant_id": "t_2",
                "form_key": "leave",
                "title": "请假单",
                "json_schema": {"type": "object"},
            },
        )
        r_other = await cli.post(
            "/api/v1/forms/records",
            json={**payload, "tenant_id": "t_2"},
            headers={IDEMPOTENCY_KEY_HEADER: "submit-leave-001", "X-Tenant-Id": "t_2", "X-Actor-Id": "u_1"},
        )
        assert r_other.status_code == 201
        assert r_other.headers.get(IDEMPOTENCY_REPLAYED_HEADER) == "false"
        assert r_other.json()["id"] != r1.json()["id"]

    await engine.dispose()


async def test_idempotency_concurrent_409_5xx_release_and_base_service_client_retry() -> None:
    app = FastAPI()
    attach_idempotency_middleware(app)
    gate = asyncio.Event()
    calls = {"slow": 0, "flaky": 0}

    @app.post("/slow")
    async def slow_op() -> dict[str, int]:
        calls["slow"] += 1
        await gate.wait()
        return {"count": calls["slow"]}

    @app.post("/flaky")
    async def flaky_op(request: Request, response: Response) -> dict[str, str]:
        calls["flaky"] += 1
        if calls["flaky"] == 1:
            response.status_code = 503
            return {"error": "transient"}
        return {"ok": "yes", "key": request.headers.get(IDEMPOTENCY_KEY_HEADER, "")}

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as cli:
        # 1. Concurrent request with same Idempotency-Key gets 409 IN_PROGRESS
        t1 = asyncio.create_task(cli.post("/slow", json={"x": 1}, headers={IDEMPOTENCY_KEY_HEADER: "k-slow"}))
        await asyncio.sleep(0.05)
        r_conflict = await cli.post("/slow", json={"x": 1}, headers={IDEMPOTENCY_KEY_HEADER: "k-slow"})
        assert r_conflict.status_code == 409
        assert r_conflict.headers.get("Retry-After") == "1"
        gate.set()
        r_first = await t1
        assert r_first.status_code == 200
        assert calls["slow"] == 1

    # 2. 5xx releases lock & BaseServiceClient with idempotency_key safely retries POST!
    svc_cli = BaseServiceClient(
        "flaky-svc",
        "http://flaky-svc",
        max_retries=3,
        transport=httpx.ASGITransport(app=app),
    )
    res = await svc_cli.post_json("/flaky", json_body={"a": 1}, idempotency_key="k-flaky-1")
    assert res == {"ok": "yes", "key": "k-flaky-1"}
    assert calls["flaky"] == 2
    await svc_cli.close()
