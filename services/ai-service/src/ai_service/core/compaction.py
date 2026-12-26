"""L0 上下文压缩器（借鉴 Pi 的 Compaction 思想）。

在长对话或多步工具调用中，早期工具返回的 JSON 往往占据 70%+ Token。
本模块在总 Token 逼近阈值时，保留系统前缀与最近 N 条原文，将早期工具输出折叠为紧凑摘要。
"""

from __future__ import annotations

from typing import Any


def estimate_tokens(text: str) -> int:
    """轻量零依赖 Token 估算（中文约 1.5 字符/token，英文约 4 字符/token，取偏保守值）。"""
    if not text:
        return 0
    ascii_count = sum(1 for ch in text if ord(ch) < 128)
    non_ascii = len(text) - ascii_count
    return max(1, int(ascii_count / 3.8 + non_ascii / 1.3))


def estimate_messages_tokens(messages: list[dict[str, Any]]) -> int:
    total = 0
    for msg in messages:
        total += 4  # role / framing overhead
        content = msg.get("content")
        if isinstance(content, str):
            total += estimate_tokens(content)
        tool_calls = msg.get("tool_calls")
        if tool_calls:
            total += estimate_tokens(str(tool_calls))
    return total


def compact_messages(
    messages: list[dict[str, Any]],
    *,
    max_context_tokens: int,
    trigger_ratio: float = 0.7,
    keep_recent_messages: int = 6,
    preview_chars: int = 220,
) -> tuple[list[dict[str, Any]], bool]:
    """当估算 Token 超过 `max_context_tokens * trigger_ratio` 时折叠早期工具结果。

    返回: (处理后的 messages 新列表, 是否实际触发了压缩)
    """
    threshold = int(max_context_tokens * trigger_ratio)
    if estimate_messages_tokens(messages) <= threshold:
        return messages, False

    if len(messages) <= keep_recent_messages + 1:
        return messages, False

    cutoff = len(messages) - keep_recent_messages
    compacted: list[dict[str, Any]] = []
    changed = False

    for idx, msg in enumerate(messages):
        if idx < cutoff and msg.get("role") == "tool":
            content = str(msg.get("content") or "")
            if len(content) > preview_chars + 40:
                shortened = (
                    f"{content[:preview_chars]}...\n"
                    f"[历史工具输出已压缩：原长 {len(content)} 字符]"
                )
                compacted.append({**msg, "content": shortened})
                changed = True
                continue
        compacted.append(msg)

    return compacted, changed
