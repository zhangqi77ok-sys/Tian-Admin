"""专家目录注入门禁：agent.delegate 不可用时不得注入委派指令。

背景（2026-12-30 综合真实 AI 评测发现）：会话禁用全部工具
（enabled_tools=[]）时，专家目录仍注入「可调用 agent.delegate」
指令，真实模型于是输出伪工具调用文本而不回答问题。RAG 上下文
已有 enable_rag 门禁，专家目录须同理看 delegate 是否可用。
"""

from __future__ import annotations

import pytest
from ai_service.core.contracts import ModelEndpoint, RunState, ToolExecContext
from ai_service.plugins.context_expert_catalog import ExpertCatalogProvider
from ai_service.plugins.context_system import SystemInstructionProvider


def _state(enabled_tools: set[str] | None) -> RunState:
    return RunState(
        session_id="s1",
        agent_id="tian-copilot",
        user_input="报销单审批人离职怎么办",
        ctx=ToolExecContext(
            user_id="u1", tenant_id="t1", root_tenant_id="t1",
            session_id="s1", trace_id="tr1",
        ),
        endpoint=ModelEndpoint(
            provider_id="p1", provider_type="openai_compat",
            base_url="http://127.0.0.1:9/v1", model_name="m",
        ),
        enabled_tools=enabled_tools,
    )


def _provider() -> ExpertCatalogProvider:
    return ExpertCatalogProvider(
        lambda: [{
            "id": "form-workflow-analyst", "name": "流程专家",
            "role": "表单与工作流", "allowed_tools": [],
        }]
    )


@pytest.mark.asyncio
async def test_catalog_hidden_when_delegate_tool_disabled() -> None:
    # 禁用全部工具、或只启用其他工具时，都不得注入委派指令
    assert await _provider().provide(_state(set())) is None
    assert await _provider().provide(_state({"weather.lookup"})) is None


@pytest.mark.asyncio
async def test_system_prompt_matches_available_tools() -> None:
    provider = SystemInstructionProvider()
    # 无工具：明令禁止编造工具调用/结果，且不下遥测工具铁律
    frag = await provider.provide(_state(set()))
    assert "严禁编造" in frag.content
    assert "必须调用 `iot.list_telemetry`" not in frag.content
    # 只启用无关工具：同样不下遥测铁律
    frag = await provider.provide(_state({"weather.lookup"}))
    assert "必须调用 `iot.list_telemetry`" not in frag.content
    # 未限制工具：保留遥测铁律
    frag = await provider.provide(_state(None))
    assert "必须调用 `iot.list_telemetry`" in frag.content


@pytest.mark.asyncio
async def test_catalog_shown_when_delegate_available() -> None:
    # 未限制工具（None）或明确启用 delegate 时照常注入
    frag = await _provider().provide(_state(None))
    assert frag is not None and "agent.delegate" in frag.content
    frag = await _provider().provide(_state({"agent.delegate"}))
    assert frag is not None and "form-workflow-analyst" in frag.content
