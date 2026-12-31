"""AI 热插拔 Agent 目录检索：按 capability/category/keyword 找专家。

背景：capabilities 已随 manifest 落盘（ADR 0002），但 GET /agents 只能
全量列出，新增 Agent 多了之后无法按能力找专家，目录检索是热插拔的
第三增量。过滤语义：多条件 AND、capability 精确匹配、keyword 模糊
匹配 id/name/role、category 精确匹配，均不区分大小写。
"""

from __future__ import annotations

import httpx
import pytest
from ai_service.api.harness_router import build_harness_router
from fastapi import FastAPI


def _client() -> httpx.AsyncClient:
    app = FastAPI()
    router, _reg = build_harness_router(hitl_tickets={})
    app.include_router(router)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def _create(client: httpx.AsyncClient, **overrides: object) -> None:
    body: dict[str, object] = {
        "id": "iot-reader",
        "name": "设备巡检专家",
        "role": "查看 IoT 设备状态",
        "system_prompt": "你是设备巡检专家。",
        "capabilities": ["iot.read", "rag.search"],
        "category": "OPS",
    }
    body.update(overrides)
    resp = await client.post("/api/v1/ai/agents", json=body)
    assert resp.status_code == 201, resp.text


@pytest.mark.asyncio
async def test_catalog_search_by_capability_category_keyword() -> None:
    async with _client() as client:
        await _create(client)
        await _create(
            client, id="form-helper", name="表单助手", role="填报单据",
            capabilities=["forms.write"], category="GENERAL",
        )

        # 按能力精确匹配（不区分大小写），默认专家无此能力不出现
        by_cap = await client.get("/api/v1/ai/agents", params={"capability": "IOT.READ"})
        assert by_cap.status_code == 200, by_cap.text
        assert [a["id"] for a in by_cap.json()] == ["iot-reader"]

        # 不存在的能力返回空列表，不报错
        none = await client.get("/api/v1/ai/agents", params={"capability": "payroll.read"})
        assert none.json() == []

        # 按分类 + 关键词组合（AND）
        combo = await client.get(
            "/api/v1/ai/agents", params={"category": "ops", "keyword": "巡检"}
        )
        assert [a["id"] for a in combo.json()] == ["iot-reader"]
        miss = await client.get(
            "/api/v1/ai/agents", params={"category": "OPS", "keyword": "表单"}
        )
        assert miss.json() == []

        # 无参数仍全量列出（含默认专家与新建两个）
        all_agents = await client.get("/api/v1/ai/agents")
        ids = {a["id"] for a in all_agents.json()}
        assert {"iot-reader", "form-helper"} <= ids
