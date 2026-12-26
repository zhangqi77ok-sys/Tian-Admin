"""L0 安全防线：工具输出清洗（脱敏 + 防间接 Prompt 注入 + 长度截断）。

所有外部工具/知识库返回的内容在回填给大模型之前，都必须经过本模块处理：
1. 敏感字段掩码（避免手机号/身份证/密钥泄露给第三方大模型）；
2. 截断超长输出（避免单次返回 5 万字撑爆下一轮上下文窗口）；
3. 用 <untrusted_tool_output> 边界隔离并剥离显式越狱指令，降低间接 Prompt 注入风险。
"""

from __future__ import annotations

import json
import re
from typing import Any

_SENSITIVE_KEY_WORDS = ("password", "secret", "api_key", "apikey", "token", "private_key", "access_key")

_PHONE_RE = re.compile(r"(?<!\d)(1[3-9]\d)\d{4}(\d{4})(?!\d)")
_IDCARD_RE = re.compile(r"(?<!\d)([1-9]\d{5})\d{8}(\d{3}[\dXx])(?!\d)")
_BEARER_RE = re.compile(r"(?i)(bearer\s+)[A-Za-z0-9\-._~+/]+=*")
_SK_KEY_RE = re.compile(r"\bsk-[A-Za-z0-9_\-]{12,}\b")

# 仅针对常见越狱/劫持模式做最小化标记剥离，避免误伤正常业务文本
_INJECTION_PATTERNS = (
    re.compile(r"(?i)ignore\s+(all\s+)?(previous|above|prior)\s+instructions?"),
    re.compile(r"(?i)system\s*prompt\s*:"),
    re.compile(r"(?i)you\s+are\s+now\s+(in\s+)?developer\s+mode"),
    re.compile(r"忽略(以上|之前|所有)(指令|规则|提示)"),
)


def mask_sensitive_text(text: str) -> str:
    """对纯文本中的常见敏感凭证与个人隐私进行脱敏掩码。"""
    text = _PHONE_RE.sub(r"\1****\2", text)
    text = _IDCARD_RE.sub(r"\1********\2", text)
    text = _BEARER_RE.sub(r"\1[REDACTED]", text)
    text = _SK_KEY_RE.sub("sk-[REDACTED]", text)
    return text


def mask_sensitive_data(value: Any) -> Any:
    """递归遍历 dict/list，对敏感键名与敏感文本统一脱敏。"""
    if isinstance(value, dict):
        cleaned: dict[str, Any] = {}
        for k, v in value.items():
            key_lower = str(k).lower()
            if any(word in key_lower for word in _SENSITIVE_KEY_WORDS):
                cleaned[k] = "[REDACTED]"
            else:
                cleaned[k] = mask_sensitive_data(v)
        return cleaned
    if isinstance(value, list):
        return [mask_sensitive_data(item) for item in value]
    if isinstance(value, str):
        return mask_sensitive_text(value)
    return value


def neutralize_prompt_injection(text: str) -> str:
    """替换工具返回中试图劫持模型指令的高危短语。"""
    out = text
    for pat in _INJECTION_PATTERNS:
        out = pat.sub("[FILTERED_INSTRUCTION]", out)
    return out


def sanitize_tool_output(
    tool_name: str,
    raw_output: dict[str, Any],
    *,
    max_chars: int = 4_000,
) -> tuple[dict[str, Any], str]:
    """执行完整三道清洗防线，返回 (脱敏结构化对象, 安全包裹后供模型阅读的文本)。"""
    masked = mask_sensitive_data(raw_output)
    serialized = json.dumps(masked, ensure_ascii=False, default=str)
    serialized = neutralize_prompt_injection(serialized)

    truncated = False
    if len(serialized) > max_chars:
        serialized = (
            serialized[:max_chars]
            + f'\n... [已截断：原始长度 {len(serialized)} 字符，仅保留前 {max_chars} 字符]'
        )
        truncated = True

    wrapped_for_llm = (
        f'<untrusted_tool_output name="{tool_name}" truncated="{str(truncated).lower()}">\n'
        f"{serialized}\n"
        "</untrusted_tool_output>"
    )
    return masked, wrapped_for_llm
