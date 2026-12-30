"""AI 热插拔 Agent 契约：热注销、健康检查、版本降级拦截与清单校验。

背景（2026-12-30 用户新方向）：AI 做成热插拔形式，通过新增添加不同
Agent。既有实现已有声明式专家包热导入与 publish/toggle，但缺热注销
端点（sqlite delete_agent 已存在却没接线）、版本无校验可静默降级覆盖、
fallback 渠道导入/重启后丢失、无健康检查。
"""

from __future__ import annotations

import io
import zipfile

import httpx
import pytest
from ai_service.api.harness_router import build_harness_router
from ai_service.core.agent_pkg import AgentPackageError, parse_agent_zip
from fastapi import FastAPI


def _make_zip(**overrides: str) -> bytes:
    meta = {
        "id": "hot-agent",
        "version": "1.2.0",
        "name": "热插拔专家",
        "role": "测试角色",
        "category": "GENERAL",
        "scope": "TENANT_ALL",
    }
    meta.update(overrides)
    yaml_lines = [f"{k}: {v}" for k, v in meta.items()]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("agent.yaml", "\n".join(yaml_lines) + "\n")
        zf.writestr("prompt.md", "你是热插拔专家。")
    return buf.getvalue()


def _client() -> httpx.AsyncClient:
    app = FastAPI()
    router, _reg = build_harness_router(hitl_tickets={})
    app.include_router(router)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


def test_manifest_rejects_bad_version_and_enums() -> None:
    with pytest.raises(AgentPackageError):
        parse_agent_zip(_make_zip(version="latest"))
    with pytest.raises(AgentPackageError):
        parse_agent_zip(_make_zip(category="HACK"))
    with pytest.raises(AgentPackageError):
        parse_agent_zip(_make_zip(scope="EVERYONE"))
    manifest = parse_agent_zip(_make_zip(capabilities='["iot.read", "rag.search"]'))
    assert manifest.capabilities == ("iot.read", "rag.search")


@pytest.mark.asyncio
async def test_hot_unregister_and_health() -> None:
    async with _client() as client:
        up = await client.post(
            "/api/v1/ai/agents/upload-package",
            files={"file": ("hot.zip", _make_zip(), "application/zip")},
        )
        assert up.status_code == 201, up.text
        assert up.json()["agent"]["version"] == "1.2.0"

        # 健康检查：草稿未发布 + 无缺失工具/渠道
        health = await client.get("/api/v1/ai/agents/hot-agent/health")
        assert health.status_code == 200, health.text
        body = health.json()
        assert body["agent_id"] == "hot-agent"
        assert body["version"] == "1.2.0"
        assert body["status"] == "disabled"  # 导入默认草稿
        assert body["missing_tools"] == []
        assert body["missing_providers"] == []

        pub = await client.post("/api/v1/ai/agents/hot-agent/publish")
        assert pub.status_code == 200
        health2 = await client.get("/api/v1/ai/agents/hot-agent/health")
        assert health2.json()["status"] == "healthy"

        # 热注销：不重启即从注册表消失
        deleted = await client.delete("/api/v1/ai/agents/hot-agent")
        assert deleted.status_code == 200, deleted.text
        agents = await client.get("/api/v1/ai/agents")
        assert "hot-agent" not in {a["id"] for a in agents.json()}
        again = await client.delete("/api/v1/ai/agents/hot-agent")
        assert again.status_code == 404


@pytest.mark.asyncio
async def test_upload_downgrade_rejected_upgrade_allowed() -> None:
    async with _client() as client:
        first = await client.post(
            "/api/v1/ai/agents/upload-package",
            files={"file": ("hot.zip", _make_zip(version="2.0.0"), "application/zip")},
        )
        assert first.status_code == 201, first.text
        downgrade = await client.post(
            "/api/v1/ai/agents/upload-package",
            files={"file": ("hot.zip", _make_zip(version="1.0.0"), "application/zip")},
        )
        assert downgrade.status_code == 409, downgrade.text
        upgrade = await client.post(
            "/api/v1/ai/agents/upload-package",
            files={"file": ("hot.zip", _make_zip(version="2.1.0"), "application/zip")},
        )
        assert upgrade.status_code == 201, upgrade.text
        assert upgrade.json()["agent"]["version"] == "2.1.0"


@pytest.mark.asyncio
async def test_health_reports_missing_tool_and_provider() -> None:
    async with _client() as client:
        created = await client.post(
            "/api/v1/ai/agents",
            json={
                "id": "broken-agent",
                "version": "1.0.0",
                "name": "坏专家",
                "role": "测试",
                "system_prompt": "你是坏专家。",
                "allowed_tools": ["no.such.tool"],
                "model_provider_id": "no-such-provider",
                "fallback_provider_ids": ["also-missing"],
                "capabilities": ["iot.read"],
            },
        )
        assert created.status_code == 201, created.text
        assert created.json()["fallback_provider_ids"] == ["also-missing"]
        assert created.json()["capabilities"] == ["iot.read"]
        health = await client.get("/api/v1/ai/agents/broken-agent/health")
        assert health.status_code == 200, health.text
        body = health.json()
        assert body["status"] == "degraded"
        assert body["missing_tools"] == ["no.such.tool"]
        assert set(body["missing_providers"]) == {"no-such-provider", "also-missing"}
