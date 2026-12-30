"""流式 usage 是累计快照而非增量，适配器不得双计 Token。

真实链路背景（2026-12-30 中转站 zai-glm-5-3-flash 实测）：流式响应在
finish 块里带一份 usage，紧接着的空 choices 尾随块里又带一份完全相同的
usage。适配器逐块原样 yield，管道逐块累加，一次请求 Token 被计两倍，
连带 token 预算、配额与评测 total_tokens 全部虚高一倍。
"""

from __future__ import annotations

import json

import httpx
from ai_service.adapters.wire_openai import OpenAICompatWireAdapter
from ai_service.core.contracts import ModelEndpoint


async def _collect(chunks: list[dict]) -> list:
    sse = "".join(f"data: {json.dumps(c, ensure_ascii=False)}\n\n" for c in chunks)
    sse += "data: [DONE]\n\n"

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=sse, headers={"Content-Type": "text/event-stream"})

    adapter = OpenAICompatWireAdapter(
        client=httpx.AsyncClient(transport=httpx.MockTransport(handler))
    )
    endpoint = ModelEndpoint(
        provider_id="p",
        provider_type="openai_compat",
        base_url="https://api.example.com/v1",
        model_name="zai-glm-5-3-flash",
    )
    return [
        c
        async for c in adapter.stream_chat(
            endpoint=endpoint, messages=[{"role": "user", "content": "hi"}], tools=[]
        )
    ]


def _usage_totals(chunks: list) -> tuple[int, int]:
    return (
        sum(c.prompt_tokens for c in chunks if c.kind == "usage"),
        sum(c.completion_tokens for c in chunks if c.kind == "usage"),
    )


async def test_duplicated_usage_snapshot_counted_once() -> None:
    """finish 块与尾随空 choices 块各带一份相同 usage，只计一次。"""
    out = await _collect(
        [
            {"choices": [{"delta": {"reasoning_content": "想"}, "finish_reason": None}]},
            {
                "choices": [{"delta": {"content": "正常"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 20, "completion_tokens": 139},
            },
            {"choices": [], "usage": {"prompt_tokens": 20, "completion_tokens": 139}},
        ]
    )
    assert _usage_totals(out) == (20, 139)
    assert [c.text for c in out if c.kind == "text_delta"] == ["正常"]


async def test_cumulative_usage_updates_emit_only_delta() -> None:
    """上游逐块下发累计 usage 时，合计须等于最终累计值而非各块之和。"""
    out = await _collect(
        [
            {
                "choices": [{"delta": {"content": "一"}, "finish_reason": None}],
                "usage": {"prompt_tokens": 20, "completion_tokens": 10},
            },
            {
                "choices": [{"delta": {"content": "二"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 20, "completion_tokens": 35},
            },
        ]
    )
    assert _usage_totals(out) == (20, 35)


async def test_single_final_usage_unchanged() -> None:
    """标准 OpenAI 形状（仅尾随块一份 usage）行为不变。"""
    out = await _collect(
        [
            {"choices": [{"delta": {"content": "好"}, "finish_reason": "stop"}]},
            {"choices": [], "usage": {"prompt_tokens": 7, "completion_tokens": 3}},
        ]
    )
    assert _usage_totals(out) == (7, 3)
