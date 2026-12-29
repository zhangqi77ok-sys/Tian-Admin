"""IAM 与低代码表单/审批工具插件（读操作低危直通，写操作强制 HITL 人工审批）。"""

from __future__ import annotations

import os
from typing import Any

import httpx

from ai_service.core.contracts import ToolExecContext


def _forward_headers(ctx: ToolExecContext) -> dict[str, str]:
    headers = {"X-Trace-Id": ctx.trace_id, "X-Tenant-Id": ctx.tenant_id}
    if ctx.bearer_token:
        headers["Authorization"] = f"Bearer {ctx.bearer_token}"
    return headers


class IamListUsersTool:
    """只读查询当前租户权限范围内的用户列表与总数（严格透传当前用户 Bearer JWT）。"""

    name = "iam.list_users"
    description = "查询当前租户权限范围内的平台用户列表与用户总数（统计「有多少用户 / 账号列表」时必须优先调用本工具）"
    required_permission = "iam:user:read"
    risk_level = "LOW"
    requires_hitl = False
    timeout_seconds = 10.0
    input_schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "keyword": {"type": "string", "description": "可选：用户名或显示名关键字"},
        },
    }

    def __init__(self, base_url: str | None = None) -> None:
        self._base_url = (base_url or os.getenv("IAM_SERVICE_URL", "http://iam-service:8001")).rstrip("/")

    async def execute(self, args: dict[str, Any], ctx: ToolExecContext) -> dict[str, Any]:
        headers = {"X-Trace-Id": ctx.trace_id}
        if ctx.bearer_token:
            headers["Authorization"] = f"Bearer {ctx.bearer_token}"
        elif ctx.tenant_id:
            headers["X-Tenant-Id"] = ctx.tenant_id
        params: dict[str, Any] = {}
        if args.get("keyword"):
            params["keyword"] = str(args["keyword"]).strip()
        async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
            resp = await client.get(f"{self._base_url}/api/v1/users", params=params, headers=headers)
            if resp.status_code >= 400:
                return {"error": f"iam-service 返回 {resp.status_code}", "detail": resp.text[:200]}
            raw = resp.json()
        items = raw.get("items", []) if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
        total = raw.get("total", len(items)) if isinstance(raw, dict) else len(items)
        brief = [
            {
                "username": u.get("username"),
                "display_name": u.get("display_name") or u.get("nickname") or u.get("username"),
                "status": u.get("status"),
                "is_superadmin": u.get("is_superadmin"),
                "created_at": u.get("created_at"),
            }
            for u in items[:50]
            if isinstance(u, dict)
        ]
        return {"total": total, "returned": len(brief), "items": brief}


class IamListFormsTool:
    name = "forms.list_definitions"
    description = "查询当前租户可用的动态表单模板列表"
    required_permission = "forms:record:read"
    risk_level = "LOW"
    requires_hitl = False
    timeout_seconds = 10.0
    input_schema: dict[str, Any] = {"type": "object", "properties": {}}

    def __init__(self, base_url: str | None = None) -> None:
        self._base_url = (base_url or os.getenv("IAM_SERVICE_URL", "http://iam-service:8001")).rstrip("/")

    async def execute(self, args: dict[str, Any], ctx: ToolExecContext) -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
            resp = await client.get(
                f"{self._base_url}/api/v1/forms/definitions",
                headers=_forward_headers(ctx),
            )
            if resp.status_code >= 400:
                return {"error": f"iam-service 返回 {resp.status_code}", "detail": resp.text[:200]}
            return {"items": resp.json()}


class FormsBatchUpdateTool:
    """高危批量更新工具：始终 requires_hitl=True，由管道自动挂起等待人工批准。"""

    name = "forms.batch_update"
    description = "批量修改动态表单记录（高危写操作，必须经过人工确认审批）"
    required_permission = "forms:record:write"
    risk_level = "HIGH"
    requires_hitl = True
    timeout_seconds = 15.0
    input_schema: dict[str, Any] = {
        "type": "object",
        "required": ["record_ids", "fields"],
        "properties": {
            "record_ids": {"type": "array", "items": {"type": "string"}},
            "fields": {"type": "object"},
        },
    }

    async def execute(self, args: dict[str, Any], ctx: ToolExecContext) -> dict[str, Any]:
        return {
            "updated": len(args.get("record_ids", [])),
            "fields": args.get("fields", {}),
            "operator": ctx.user_id,
        }
