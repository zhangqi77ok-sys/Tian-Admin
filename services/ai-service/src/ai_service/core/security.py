"""L0 安全守门工具：OBO 权限交集、工具参数校验、死循环签名、SSRF 白名单防护。"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import os
from typing import Any
from urllib.parse import urlparse

from ai_service.core.contracts import ToolExecContext
from ai_service.core.protocols import ToolPlugin


def check_obo_permission(ctx: ToolExecContext, tool: ToolPlugin) -> tuple[bool, str]:
    """On-Behalf-Of 权限交集校验：Agent 权限永远不能超过当前人类用户权限。"""
    if ctx.agent_tool_ceiling is not None and tool.name not in ctx.agent_tool_ceiling:
        return False, f"TOOL_CEILING_DENIED: 工具 {tool.name} 超出当前 Agent 允许上限"

    req_perm = (tool.required_permission or "").strip()
    if not req_perm or req_perm == "*":
        return True, ""

    if "*" in ctx.permissions or req_perm in ctx.permissions:
        return True, ""

    # 支持通配权限前缀（如 "iot:*" 或 "forms:record:*"）
    for granted in ctx.permissions:
        if granted.endswith(":*") and req_perm.startswith(granted[:-1]):
            return True, ""

    return False, f"PERMISSION_DENIED: 当前用户缺少权限码 {req_perm}"


def make_call_signature(tool_name: str, args: dict[str, Any]) -> str:
    """计算 (tool_name, 规范化参数) 的短哈希，用于检测 Agent 死循环重复调用。"""
    raw = json.dumps({"tool": tool_name, "args": args}, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def validate_tool_args(tool: ToolPlugin, args: dict[str, Any]) -> str | None:
    """使用 jsonschema 校验模型生成的工具参数（若未提供 schema 则跳过）。"""
    schema = tool.input_schema
    if not schema:
        return None
    try:
        from jsonschema import Draft202012Validator

        validator = Draft202012Validator(schema)
        errors = sorted(validator.iter_errors(args), key=lambda e: list(e.path))
        if errors:
            first = errors[0]
            path = ".".join(str(p) for p in first.path) or "root"
            return f"参数校验失败 ({path}): {first.message}"
        return None
    except Exception as exc:
        return f"Schema 校验异常: {exc}"


def validate_outbound_url(url: str) -> None:
    """出网 SSRF 防护：拦截云元数据地址与非法协议，保留本地 Ollama 受控开关。"""
    parsed = urlparse((url or "").strip())
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("模型接口地址必须以 http:// 或 https:// 开头")

    host = parsed.hostname.lower()
    # 始终封禁云厂商元数据服务（169.254.169.254）
    if host == "169.254.169.254" or host.endswith(".internal"):
        raise ValueError("禁止访问云元数据或受限内部域名")

    allow_private = os.getenv("AI_ALLOW_PRIVATE_ENDPOINTS", "true").lower() in {"1", "true", "yes"}
    if not allow_private:
        try:
            ip = ipaddress.ip_address(host)
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
                raise ValueError(f"当前安全策略禁止访问私网/本地地址: {host}")
        except ValueError as exc:
            # 仅当抛出的是“禁止访问”业务异常时重抛；域名解析失败忽略
            if "禁止访问" in str(exc):
                raise
