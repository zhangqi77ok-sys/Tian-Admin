"""上下文压缩须覆盖长对话历史，而不只是工具输出。

真实链路背景：会话历史从账本恢复最近 40 条事件，单条用户消息可达
16000 字符；若压缩只折叠 tool 消息，长对话估算 Token 远超渠道
context_window 时仍原样发送，上游必然以上下文超限报错。
"""

from __future__ import annotations

from ai_service.core.compaction import compact_messages, estimate_messages_tokens


def _long_history(turns: int = 20) -> list[dict]:
    msgs: list[dict] = [{"role": "system", "content": "你是天枢助手。"}]
    for i in range(turns):
        msgs.append({"role": "user", "content": f"第{i}轮问题：" + "查" * 3000})
        msgs.append({"role": "assistant", "content": f"第{i}轮回答：" + "答" * 3000})
    msgs.append({"role": "user", "content": "最新问题：总结一下"})
    return msgs


def test_compaction_folds_long_dialogue_history() -> None:
    msgs = _long_history()
    assert estimate_messages_tokens(msgs) > 32768
    compacted, changed = compact_messages(msgs, max_context_tokens=32768)
    assert changed is True
    # 压缩后估算须落回触发阈值（0.7 * context_window）以内
    assert estimate_messages_tokens(compacted) <= int(32768 * 0.7)
    # 系统前缀与最新一轮原文保留
    assert compacted[0] == {"role": "system", "content": "你是天枢助手。"}
    assert compacted[-1]["content"] == "最新问题：总结一下"
    assert any("历史" in str(m.get("content")) and "压缩" in str(m.get("content")) for m in compacted)


def test_compaction_keeps_tool_call_pairing() -> None:
    msgs: list[dict] = [{"role": "system", "content": "系统"}]
    for i in range(10):
        msgs.append({"role": "user", "content": "问" * 4000})
        msgs.append(
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {"id": f"call_{i}", "type": "function",
                     "function": {"name": "iot.list_devices", "arguments": "{}"}}
                ],
            }
        )
        msgs.append({"role": "tool", "tool_call_id": f"call_{i}", "content": "果" * 4000})
        msgs.append({"role": "assistant", "content": "答" * 4000})
    msgs.append({"role": "user", "content": "继续"})
    compacted, changed = compact_messages(msgs, max_context_tokens=8192)
    assert changed is True
    # 不得留下孤儿 tool 消息，也不得留下无 tool 结果的 assistant tool_calls
    seen_call_ids: set[str] = set()
    for m in compacted:
        if m.get("role") == "assistant" and m.get("tool_calls"):
            seen_call_ids.update(tc["id"] for tc in m["tool_calls"])
        if m.get("role") == "tool":
            assert m["tool_call_id"] in seen_call_ids
    answered = {m["tool_call_id"] for m in compacted if m.get("role") == "tool"}
    assert seen_call_ids <= answered
    assert compacted[-1]["content"] == "继续"


def test_compaction_noop_under_threshold() -> None:
    msgs = [{"role": "system", "content": "系统"}, {"role": "user", "content": "你好"}]
    compacted, changed = compact_messages(msgs, max_context_tokens=32768)
    assert changed is False
    assert compacted == msgs
