"""L0 上下文压缩器（借鉴 Pi 的 Compaction 思想）。

在长对话或多步工具调用中，早期工具返回的 JSON 往往占据 70%+ Token，
长对话历史本身也会撑爆上下文窗口。本模块在总 Token 逼近阈值时：
先把早期工具输出折叠为紧凑摘要；仍超限时省略最早的对话消息并留
一条压缩说明。系统前缀与最近 N 条原文始终保留，assistant 的
tool_calls 与其 tool 结果成对保留/省略，避免上游协议校验失败。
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


def _drop_orphan_tool_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """删除失去配对的 tool 结果与无结果的 assistant tool_calls，保证协议合法。"""
    answered = {m.get("tool_call_id") for m in messages if m.get("role") == "tool"}
    kept: list[dict[str, Any]] = []
    seen_call_ids: set[Any] = set()
    for msg in messages:
        if msg.get("role") == "assistant" and msg.get("tool_calls"):
            calls = [tc for tc in msg["tool_calls"] if tc.get("id") in answered]
            if not calls:
                # 工具调用与其结果已被一并省略；有正文则保留正文，无正文整条丢弃
                if msg.get("content"):
                    kept.append({k: v for k, v in msg.items() if k != "tool_calls"})
                continue
            seen_call_ids.update(tc.get("id") for tc in calls)
            kept.append({**msg, "tool_calls": calls})
        elif msg.get("role") == "tool":
            if msg.get("tool_call_id") in seen_call_ids:
                kept.append(msg)
        else:
            kept.append(msg)
    return kept


def compact_messages(
    messages: list[dict[str, Any]],
    *,
    max_context_tokens: int,
    trigger_ratio: float = 0.7,
    keep_recent_messages: int = 6,
    preview_chars: int = 220,
) -> tuple[list[dict[str, Any]], bool]:
    """当估算 Token 超过 `max_context_tokens * trigger_ratio` 时压缩上下文。

    两级策略：先折叠早期工具输出；仍超限则从最早的非系统消息开始
    省略（系统前缀与最近 `keep_recent_messages` 条不动），并插入一条
    压缩说明让模型知道历史被省略。返回 (处理后的 messages, 是否触发)。
    """
    threshold = int(max_context_tokens * trigger_ratio)
    if estimate_messages_tokens(messages) <= threshold:
        return messages, False

    if len(messages) <= keep_recent_messages + 1:
        return messages, False

    cutoff = len(messages) - keep_recent_messages
    compacted: list[dict[str, Any]] = []
    changed = False

    # 第一级：折叠早期工具输出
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

    if estimate_messages_tokens(compacted) <= threshold:
        return compacted, changed

    # 第二级：省略最早的非系统消息，直到落回阈值或只剩系统前缀+最近消息
    prefix_len = 0
    while prefix_len < len(compacted) and compacted[prefix_len].get("role") == "system":
        prefix_len += 1
    min_len = prefix_len + keep_recent_messages
    omitted = 0
    while len(compacted) > min_len and estimate_messages_tokens(compacted) > threshold:
        del compacted[prefix_len]
        omitted += 1
    if omitted:
        changed = True
        compacted = _drop_orphan_tool_messages(compacted)
        note = {
            "role": "system",
            "content": f"[历史对话已压缩：省略了 {omitted} 条早期消息，如需细节请向用户确认]",
        }
        compacted.insert(prefix_len, note)

    return compacted, changed
