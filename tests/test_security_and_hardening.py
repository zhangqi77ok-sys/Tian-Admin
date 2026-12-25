"""Regression tests for P0/P1/P2 security, sandbox, auth, MQTT, and workflow DSL hardening."""

from __future__ import annotations

import io
import json
import zipfile

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from iam_service.api.workflow_router import _normalize_graph_dsl
from iot_service.mqtt_worker import _build_connect
from iot_service.plugin_runtime import load_plugin_driver, validate_and_save_plugin_zip
from tian_auth_sdk.context import TenantContext
from tian_auth_sdk.service_auth import install_service_auth
from tian_auth_sdk.token import TokenConfig, create_access_token, sign_internal_context


def _make_plugin_zip(code: str, plugin_code: str = "evil-test", cls_name: str = "EvilDriver") -> bytes:
    buf = io.BytesIO()
    manifest = {
        "plugin_code": plugin_code,
        "name": "Test Plugin",
        "version": "1.0.0",
        "protocol": "HTTP",
        "entry_point": f"driver:{cls_name}",
    }
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("manifest.json", json.dumps(manifest))
        zf.writestr("driver.py", code)
    return buf.getvalue()


def test_plugin_sandbox_blocks_dangerous_imports_and_calls() -> None:
    malicious_cases = [
        "import os\nclass EvilDriver:\n    def decode(self, p): return os.listdir('/')\n",
        "from subprocess import Popen\nclass EvilDriver:\n    def decode(self, p): return {}\n",
        "class EvilDriver:\n    def decode(self, p): return open('/etc/passwd').read()\n",
        "class EvilDriver:\n    def decode(self, p): return eval('1+1')\n",
        "class EvilDriver:\n    def decode(self, p): return ().__class__.__bases__\n",
    ]
    for src in malicious_cases:
        with pytest.raises(ValueError, match="禁止"):
            validate_and_save_plugin_zip(_make_plugin_zip(src))


def test_plugin_sandbox_allows_safe_codec(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr("iot_service.plugin_runtime.PLUGIN_DIR", tmp_path)
    safe_code = """
import json
import math

class SafeDriver:
    def decode(self, raw_payload: dict) -> dict:
        return {
            "device_code": str(raw_payload.get("sn", "")),
            "properties": {"temp": round(math.fabs(float(raw_payload.get("t", 0))), 2)},
            "events": [],
        }
"""
    meta = validate_and_save_plugin_zip(_make_plugin_zip(safe_code, "safe-codec", "SafeDriver"))
    driver = load_plugin_driver(meta["package_path"], meta["entry_point"])
    out = driver.decode({"sn": "DEV-1", "t": -23.456})
    assert out["device_code"] == "DEV-1"
    assert out["properties"]["temp"] == 23.46


def test_workflow_graph_dsl_normalization() -> None:
    raw = {
        "nodes": [
            {"id": "start_1", "type": "start", "data": {"label": "发起", "nodeType": "start"}},
            {"id": "approve_1", "data": {"label": "审批", "nodeType": "approval"}},
        ],
        "edges": [
            {"source": "start_1", "target": "approve_1"},
            {"source": "broken_only"},
        ],
    }
    norm = _normalize_graph_dsl(raw)
    assert len(norm["nodes"]) == 2
    assert norm["nodes"][0]["position"] == {"x": 60, "y": 140}
    assert norm["nodes"][1]["position"] == {"x": 300, "y": 140}
    assert len(norm["edges"]) == 1
    assert norm["edges"][0]["id"] == "edge_0_start_1_approve_1"


def test_mqtt_connect_packet_encodes_credentials() -> None:
    pkt_anon = _build_connect("cli-1")
    pkt_auth = _build_connect("cli-1", username="tian_iot", password="secret")
    assert b"tian_iot" not in pkt_anon
    assert b"tian_iot" in pkt_auth
    assert b"secret" in pkt_auth
    # Flags byte for username + password + clean_session is 0xC2
    assert bytes([0x04, 0xC2]) in pkt_auth


@pytest.mark.asyncio
async def test_service_auth_middleware_enforces_jwt_internal_and_ingest_key(monkeypatch) -> None:
    secret = "test-jwt-secret-32-bytes-minimum!!"
    internal_secret = "test-internal-hmac-secret-32bytes!"
    monkeypatch.setenv("JWT_SECRET", secret)
    monkeypatch.setenv("INTERNAL_AUTH_SECRET", internal_secret)
    monkeypatch.setenv("IOT_INGEST_API_KEY", "edge-key-123")

    app = FastAPI()
    install_service_auth(app, ingest_key_prefixes=("/api/v1/iot/ingest/",), enforce=True)

    @app.get("/healthz")
    async def healthz():
        return {"ok": True}

    @app.get("/api/v1/protected")
    async def protected():
        return {"ok": True}

    @app.post("/api/v1/iot/ingest/demo")
    async def ingest():
        return {"ingested": True}

    ctx = TenantContext(
        user_id="u-1",
        actor_tenant_id="t-1",
        effective_tenant_id="t-1",
        root_tenant_id="t-1",
        effective_tenant_path="/t-1/",
        db_shard_key="shard_01",
        perm_version=1,
        trace_id="0123456789abcdef0123456789abcdef",
    )
    jwt_token = create_access_token(ctx, TokenConfig(secret_key=secret))
    signed_ctx = sign_internal_context(ctx, internal_secret)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.get("/healthz")).status_code == 200
        assert (await client.get("/api/v1/protected")).status_code == 401
        assert (await client.get("/api/v1/protected", headers={"Authorization": "Bearer bad.token.val"})).status_code == 401
        assert (await client.get("/api/v1/protected", headers={"Authorization": f"Bearer {jwt_token}"})).status_code == 200
        assert (await client.get("/api/v1/protected", headers={"X-Internal-Context": signed_ctx})).status_code == 200
        assert (await client.post("/api/v1/iot/ingest/demo")).status_code == 401
        assert (await client.post("/api/v1/iot/ingest/demo", headers={"X-IoT-Ingest-Key": "edge-key-123"})).status_code == 200
