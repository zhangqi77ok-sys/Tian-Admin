"""Tests for 10M-scale AuthZ revocation, Valkey idempotency, Prometheus metrics, and IoT backpressure."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from iot_service.main import _batch_writer
from tian_auth_sdk.context import TenantContext
from tian_auth_sdk.governance import install_service_governance
from tian_auth_sdk.revocation import RevocationStore
from tian_auth_sdk.service_auth import install_service_auth
from tian_auth_sdk.token import TokenConfig, create_access_token


@pytest.mark.asyncio
async def test_instant_revocation_jti_and_perm_version(monkeypatch) -> None:
    secret = "test-jwt-secret-32-bytes-minimum!!"
    monkeypatch.setenv("JWT_SECRET", secret)
    rev_store = RevocationStore(valkey_url="")

    app = FastAPI()
    install_service_auth(app, enforce=True, revocation_store=rev_store)

    @app.get("/api/v1/ping")
    async def ping():
        return {"pong": True}

    ctx = TenantContext(
        user_id="u-rev",
        actor_tenant_id="t-1",
        effective_tenant_id="t-1",
        root_tenant_id="t-1",
        effective_tenant_path="/t-1/",
        db_shard_key="shard_01",
        perm_version=2,
        trace_id="0123456789abcdef0123456789abcdef",
    )
    tok1 = create_access_token(ctx, TokenConfig(secret_key=secret), extra_claims={"jti": "jti-001"})
    tok2 = create_access_token(ctx, TokenConfig(secret_key=secret), extra_claims={"jti": "jti-002"})

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.get("/api/v1/ping", headers={"Authorization": f"Bearer {tok1}"})).status_code == 200
        # Revoke tok1 via jti (simulating logout)
        await rev_store.revoke_jti("jti-001", ttl_seconds=3600)
        assert (await client.get("/api/v1/ping", headers={"Authorization": f"Bearer {tok1}"})).status_code == 401
        assert (await client.get("/api/v1/ping", headers={"Authorization": f"Bearer {tok2}"})).status_code == 200
        # Bump perm_version to 3 (simulating offboard / role change) -> tok2 (perm_version=2) immediately rejected
        await rev_store.set_min_perm_version("u-rev", "t-1", 3)
        res = await client.get("/api/v1/ping", headers={"Authorization": f"Bearer {tok2}"})
        assert res.status_code == 401
        assert "perm_version" in res.json()["detail"]


@pytest.mark.asyncio
async def test_governance_idempotency_and_prometheus_metrics() -> None:
    app = FastAPI()
    install_service_governance(app, service_name="test-svc")
    counter = {"n": 0}

    @app.post("/api/v1/items")
    async def create_item():
        counter["n"] += 1
        return {"created_seq": counter["n"]}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r1 = await client.post("/api/v1/items", headers={"Idempotency-Key": "idem-abc-1"})
        r2 = await client.post("/api/v1/items", headers={"Idempotency-Key": "idem-abc-1"})
        assert r1.status_code == 200 and r1.json()["created_seq"] == 1
        assert r2.status_code == 200 and r2.json()["created_seq"] == 1
        assert r2.headers.get("X-Idempotent-Replay") == "true"
        assert counter["n"] == 1

        metrics_res = await client.get("/metrics")
        assert metrics_res.status_code == 200
        assert 'tian_http_requests_total{service="test-svc"' in metrics_res.text
        assert 'tian_http_request_duration_seconds_sum{service="test-svc"' in metrics_res.text


def test_iot_batch_writer_backpressure_preserves_alarms() -> None:
    writer = type(_batch_writer)()
    writer.max_queue_rows = 2
    writer._rows = [{"metric_key": "t", "is_alarm": False}, {"metric_key": "t", "is_alarm": False}]
    writer.enqueue(
        [
            {"metric_key": "humidity", "is_alarm": False},
            {"metric_key": "temperature", "is_alarm": True},
        ],
        {},
    )
    assert writer.dropped_backpressure == 1
    assert len(writer._rows) == 3
    assert writer._rows[-1]["is_alarm"] is True


@pytest.mark.asyncio
async def test_backend_plugin_registry_mount_and_disable(monkeypatch) -> None:
    from fastapi import APIRouter
    from tian_auth_sdk.plugin_kit import BackendPlugin, BackendPluginRegistry

    monkeypatch.setenv("DISABLED_PLUGINS", "opt-mod,core-kern")
    r_core = APIRouter()
    r_opt = APIRouter()

    @r_core.get("/core-ping")
    async def core_ping():
        return {"ok": "core"}

    @r_opt.get("/opt-ping")
    async def opt_ping():
        return {"ok": "opt"}

    app = FastAPI()
    reg = BackendPluginRegistry()
    reg.register(BackendPlugin(id="core-kern", name="Kernel", tier="L0_KERNEL", routers=(r_core,)))
    reg.register(BackendPlugin(id="opt-mod", name="Optional", tier="L1_MODULE", routers=(r_opt,)))
    reg.mount_all(app)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # L0_KERNEL cannot be disabled by env var
        assert (await client.get("/core-ping")).status_code == 200
        # L1_MODULE disabled via DISABLED_PLUGINS is not mounted
        assert (await client.get("/opt-ping")).status_code == 404
        # Introspection endpoint reports both plugins accurately
        res = await client.get("/api/v1/system/plugins")
        assert res.status_code == 200
        by_id = {p["id"]: p for p in res.json()}
        assert by_id["core-kern"]["enabled"] is True
        assert by_id["opt-mod"]["enabled"] is False

