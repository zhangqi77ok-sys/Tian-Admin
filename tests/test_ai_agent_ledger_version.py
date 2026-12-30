"""热插拔第二增量：会话事件账本记录 agent_id 与 agent_version。

背景：ADR 0002 后续增量。Agent 可热升级后，历史会话必须能按当时
运行的版本复盘；账本事件若不带版本，升级后无法区分哪版产出。
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import pytest
from ai_service.adapters.ledger_memory import InMemorySessionLedger
from ai_service.adapters.sqlite_store import SqliteSessionLedger
from ai_service.core.contracts import (
    EventType,
    ModelEndpoint,
    RunState,
    ToolExecContext,
    WireChunk,
)
from ai_service.core.pipeline import AgentPipeline
from ai_service.core.registry import HarnessRegistry


class _Wire:
    """确定性模拟模型适配器。"""

    provider_type = "mock"

    async def stream_chat(
        self, *, endpoint: ModelEndpoint, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> AsyncIterator[WireChunk]:
        yield WireChunk(kind="text_delta", text="好的")
        yield WireChunk(kind="usage", prompt_tokens=3, completion_tokens=1)


def _state() -> RunState:
    return RunState(
        session_id="s-ver",
        agent_id="hot-agent",
        agent_version="2.1.0",
        user_input="你好",
        ctx=ToolExecContext(
            user_id="u-1", tenant_id="group-a", root_tenant_id="group-a",
            session_id="s-ver", trace_id="tr-ver",
        ),
        endpoint=ModelEndpoint(
            provider_id="mock-p", provider_type="mock",
            base_url="https://api.example.com/v1", model_name="mock-llm",
        ),
        enable_rag=False,
    )


@pytest.mark.asyncio
async def test_pipeline_ledger_events_carry_agent_version() -> None:
    ledger = InMemorySessionLedger()
    pipeline = AgentPipeline(registry=HarnessRegistry().register_model(_Wire()), ledger=ledger)
    _ = [ev async for ev in pipeline.run(_state())]
    events = await ledger.list_events(session_id="s-ver", root_tenant_id="group-a")
    assert events, "账本应至少有用户与助手事件"
    for e in events:
        assert e.agent_id == "hot-agent"
        assert e.agent_version == "2.1.0"


@pytest.mark.asyncio
async def test_sqlite_ledger_persists_agent_version(tmp_path: Any) -> None:
    store = SqliteSessionLedger(str(tmp_path / "ai.db"))
    await store.append(
        session_id="s1", root_tenant_id="group-a", event_type=EventType.ASSISTANT_MESSAGE,
        payload={"content": "答"}, trace_id="tr-1",
        agent_id="hot-agent", agent_version="2.1.0",
    )
    events = await store.list_events(session_id="s1", root_tenant_id="group-a")
    assert events[0].agent_id == "hot-agent"
    assert events[0].agent_version == "2.1.0"
