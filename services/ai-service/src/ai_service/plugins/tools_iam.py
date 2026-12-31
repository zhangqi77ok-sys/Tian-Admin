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
        # 只拉一页明细，总数认后端 X-Total-Count，避免大数据量全量回填
        params: dict[str, Any] = {"limit": 50, "offset": 0}
        if args.get("keyword"):
            params["keyword"] = str(args["keyword"]).strip()
        async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
            resp = await client.get(f"{self._base_url}/api/v1/users", params=params, headers=headers)
            if resp.status_code >= 400:
                return {"error": f"iam-service 返回 {resp.status_code}", "detail": resp.text[:200]}
            raw = resp.json()
            header_total = resp.headers.get("x-total-count")
        items = raw.get("items", []) if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
        if header_total is not None:
            total = int(header_total)
        else:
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


class FormsListRecordsTool:
    """只读查询当前集团表单单据（透传 Bearer，后端按集团锁定）。"""

    name = "forms.list_records"
    description = (
        "查询当前集团的表单业务单据列表（可按 form_key、biz_status 过滤，"
        "含单据号/标题/状态/填报人/表单数据；查单据、报销单、工单明细时优先调用）"
    )
    required_permission = "forms:record:read"
    risk_level = "LOW"
    requires_hitl = False
    timeout_seconds = 10.0
    input_schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "form_key": {"type": "string", "description": "可选：表单标识"},
            "biz_status": {
                "type": "string",
                "description": "可选：DRAFT | SUBMITTED | APPROVED | REJECTED",
            },
            "page_size": {"type": "integer", "minimum": 1, "maximum": 50},
        },
    }

    def __init__(self, base_url: str | None = None) -> None:
        self._base_url = (base_url or os.getenv("IAM_SERVICE_URL", "http://iam-service:8001")).rstrip("/")

    async def execute(self, args: dict[str, Any], ctx: ToolExecContext) -> dict[str, Any]:
        params: dict[str, Any] = {
            "limit": min(50, max(1, int(args.get("page_size") or 20))),
            "offset": 0,
        }
        for key in ("form_key", "biz_status"):
            if args.get(key):
                params[key] = str(args[key]).strip()
        async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
            resp = await client.get(
                f"{self._base_url}/api/v1/forms/records",
                params=params,
                headers=_forward_headers(ctx),
            )
            if resp.status_code >= 400:
                return {"error": f"iam-service 返回 {resp.status_code}", "detail": resp.text[:200]}
            raw = resp.json()
            header_total = resp.headers.get("x-total-count")
        items = raw if isinstance(raw, list) else []
        brief = [
            {
                "record_no": r.get("record_no"),
                "title": r.get("title"),
                "form_key": r.get("form_key"),
                "biz_status": r.get("biz_status"),
                "reporter_id": r.get("reporter_id"),
                "form_data": r.get("form_data"),
                "created_at": r.get("created_at"),
            }
            for r in items
            if isinstance(r, dict)
        ]
        total = int(header_total) if header_total is not None else len(brief)
        return {"total": total, "returned": len(brief), "items": brief}


class WorkflowsListTodoTool:
    """只读查询当前用户待办审批任务（后端强制本人，不可查他人）。"""

    name = "workflows.list_todo"
    description = (
        "查询当前登录用户本人的待办审批任务（待审批/待处理事项；"
        "问「我有多少待办、待我审批什么」时优先调用）"
    )
    required_permission = "sys:wf:task"
    risk_level = "LOW"
    requires_hitl = False
    timeout_seconds = 10.0
    input_schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "page_size": {"type": "integer", "minimum": 1, "maximum": 50},
        },
    }

    def __init__(self, base_url: str | None = None) -> None:
        self._base_url = (base_url or os.getenv("IAM_SERVICE_URL", "http://iam-service:8001")).rstrip("/")

    async def execute(self, args: dict[str, Any], ctx: ToolExecContext) -> dict[str, Any]:
        params = {"limit": min(50, max(1, int(args.get("page_size") or 20))), "offset": 0}
        async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
            resp = await client.get(
                f"{self._base_url}/api/v1/workflows/tasks/todo",
                params=params,
                headers=_forward_headers(ctx),
            )
            if resp.status_code >= 400:
                return {"error": f"iam-service 返回 {resp.status_code}", "detail": resp.text[:200]}
            raw = resp.json()
            header_total = resp.headers.get("x-total-count")
        items = raw if isinstance(raw, list) else []
        brief = [
            {
                "instance_title": t.get("instance_title"),
                "node_name": t.get("node_name"),
                "wf_key": t.get("wf_key"),
                "status": t.get("status"),
                "created_at": t.get("created_at"),
            }
            for t in items
            if isinstance(t, dict)
        ]
        total = int(header_total) if header_total is not None else len(brief)
        return {"total": total, "returned": len(brief), "items": brief}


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
