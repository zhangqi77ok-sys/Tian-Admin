"""OpenAI 兼容流式线协议适配器（借鉴 Pi 的统一线协议思想）。

一套代码通吃 DeepSeek / 通义千问 / Kimi / OpenAI / 本地 Ollama / vLLM。
特点：
- 复用进程级 `httpx.AsyncClient` 连接池，消除每次请求的 TLS 握手开销；
- 内置 SSRF 出网校验，禁止访问云元数据地址；
- 完整拼接流式 `delta.tool_calls` 分片，兼容各家 OpenAI-compat 细节差异。
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

import httpx

from ai_service.core.contracts import ModelEndpoint, WireChunk, WireToolCall
from ai_service.core.security import validate_outbound_url


class OpenAICompatWireAdapter:
    """实现 ModelWireAdapter Protocol 的 OpenAI `/chat/completions` 流式适配器。"""

    provider_type = "openai_compat"

    def __init__(self, client: httpx.AsyncClient | None = None) -> None:
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(
            limits=httpx.Limits(max_connections=100, max_keepalive_connections=30),
            timeout=httpx.Timeout(connect=5.0, read=60.0, write=10.0, pool=5.0),
        )

    async def close(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def stream_chat(
        self,
        *,
        endpoint: ModelEndpoint,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> AsyncIterator[WireChunk]:
        base = endpoint.base_url.rstrip("/")
        url = base if base.endswith("/chat/completions") else f"{base}/chat/completions"
        validate_outbound_url(url)

        headers = {"Content-Type": "application/json"}
        if endpoint.api_key:
            headers["Authorization"] = f"Bearer {endpoint.api_key}"

        body: dict[str, Any] = {
            "model": endpoint.model_name,
            "messages": messages,
            "stream": True,
            "stream_options": {"include_usage": True},
            "max_tokens": endpoint.max_output_tokens,
        }
        # 仅对 Ollama / Qwen3 vLLM 等支持关闭思考链的上游下发控制字段，避免标准 OpenAI/Gemini 接口 400
        low_url = url.lower()
        if not endpoint.enable_thinking:
            if "11434" in low_url or "ollama" in low_url:
                body["think"] = False
            elif "vllm" in low_url or ":8000" in low_url or "trycloudflare" in low_url:
                body["chat_template_kwargs"] = {"enable_thinking": False}
        if tools:
            body["tools"] = tools
            body["tool_choice"] = "auto"

        # 累积流式分片中的 tool_calls（index -> {id, name, args}）
        partial_calls: dict[int, dict[str, str]] = {}
        attempt_bodies = [body]
        # 降级 1：去掉可能不被上游识别的 think / chat_template_kwargs
        if "think" in body or "chat_template_kwargs" in body:
            attempt_bodies.append({k: v for k, v in body.items() if k not in ("think", "chat_template_kwargs")})
        # 降级 2：若上游模型（如 qwen2.5vl:7b）不支持 function calling，自动去掉 tools 无感重试
        if "tools" in body:
            attempt_bodies.append(
                {k: v for k, v in body.items() if k not in ("tools", "tool_choice", "think", "chat_template_kwargs")}
            )

        for idx_attempt, req_body in enumerate(attempt_bodies):
            # usage 是单次请求的累计快照而非增量：部分上游在 finish 块与尾随
            # 空 choices 块各发一份相同 usage，逐块原样下发会被管道双计。
            # 这里只下发相对上一份快照的增量，合计恒等于最终累计值。
            seen_prompt_tokens = 0
            seen_completion_tokens = 0
            async with self._client.stream(
                "POST",
                url,
                headers=headers,
                json=req_body,
                timeout=endpoint.timeout_seconds,
            ) as resp:
                if resp.status_code >= 400:
                    detail = (await resp.aread()).decode("utf-8", errors="replace")[:400]
                    low_detail = detail.lower()
                    has_next = idx_attempt + 1 < len(attempt_bodies)
                    if resp.status_code == 400 and has_next and (
                        "does not support tools" in low_detail
                        or "tools is not supported" in low_detail
                        or "tool use" in low_detail
                        or "unknown field" in low_detail
                        or "extra_forbidden" in low_detail
                        or "chat_template_kwargs" in low_detail
                        or "unexpected keyword" in low_detail
                        or '"think"' in low_detail
                    ):
                        continue
                    raise RuntimeError(f"LLM 上游错误 ({resp.status_code}): {detail}")

                async for raw_line in resp.aiter_lines():
                    line = raw_line.strip()
                    if not line or not line.startswith("data:"):
                        continue
                    payload_str = line[5:].strip()
                    if payload_str == "[DONE]":
                        break
                    try:
                        event = json.loads(payload_str)
                    except json.JSONDecodeError:
                        continue

                    usage = event.get("usage")
                    if isinstance(usage, dict):
                        prompt_tokens = int(usage.get("prompt_tokens") or 0)
                        completion_tokens = int(usage.get("completion_tokens") or 0)
                        delta_prompt = max(0, prompt_tokens - seen_prompt_tokens)
                        delta_completion = max(0, completion_tokens - seen_completion_tokens)
                        seen_prompt_tokens = max(seen_prompt_tokens, prompt_tokens)
                        seen_completion_tokens = max(seen_completion_tokens, completion_tokens)
                        if delta_prompt or delta_completion:
                            yield WireChunk(
                                kind="usage",
                                prompt_tokens=delta_prompt,
                                completion_tokens=delta_completion,
                            )

                    choices = event.get("choices") or []
                    if not choices:
                        continue
                    choice = choices[0]
                    delta = choice.get("delta") or {}

                    if delta.get("reasoning_content"):
                        yield WireChunk(kind="reasoning_delta", text=str(delta["reasoning_content"]))
                    elif delta.get("reasoning"):
                        yield WireChunk(kind="reasoning_delta", text=str(delta["reasoning"]))

                    if delta.get("content"):
                        yield WireChunk(kind="text_delta", text=str(delta["content"]))

                    for tc_delta in delta.get("tool_calls") or []:
                        idx = int(tc_delta.get("index", 0))
                        buf = partial_calls.setdefault(idx, {"id": "", "name": "", "args": ""})
                        if tc_delta.get("id"):
                            buf["id"] = str(tc_delta["id"])
                        fn = tc_delta.get("function") or {}
                        if fn.get("name"):
                            buf["name"] += str(fn["name"])
                        if fn.get("arguments"):
                            buf["args"] += str(fn["arguments"])

                    finish_reason = choice.get("finish_reason")
                    if finish_reason:
                        for idx in sorted(partial_calls.keys()):
                            buf = partial_calls[idx]
                            yield WireChunk(
                                kind="tool_call",
                                tool_call=WireToolCall(
                                    call_id=buf["id"] or f"call_{idx}",
                                    name=buf["name"],
                                    arguments_raw=buf["args"],
                                ),
                            )
                        partial_calls.clear()
                        yield WireChunk(kind="finish", finish_reason=str(finish_reason))
                # 兜底：部分 OpenAI 兼容上游在流结束时丢失 finish_reason，确保已累积的 tool_calls 不被静默丢弃
                if partial_calls:
                    for idx in sorted(partial_calls.keys()):
                        buf = partial_calls[idx]
                        if buf["name"]:
                            yield WireChunk(
                                kind="tool_call",
                                tool_call=WireToolCall(
                                    call_id=buf["id"] or f"call_{idx}",
                                    name=buf["name"],
                                    arguments_raw=buf["args"],
                                ),
                            )
                    partial_calls.clear()
                return
