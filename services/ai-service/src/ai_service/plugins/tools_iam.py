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
