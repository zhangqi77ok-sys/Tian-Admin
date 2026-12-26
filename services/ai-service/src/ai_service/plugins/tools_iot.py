"""IoT 业务只读工具插件（严格透传当前用户 Bearer JWT 与 traceparent）。"""

from __future__ import annotations

import os
from typing import Any

import httpx

from ai_service.core.contracts import ToolExecContext


def _build_forward_headers(ctx: ToolExecContext) -> dict[str, str]:
    """构造零信任下游透传请求头：严禁使用超管凭证替代当前用户。"""
    headers = {"X-Trace-Id": ctx.trace_id, "X-Tenant-Id": ctx.tenant_id}
    if ctx.bearer_token:
        headers["Authorization"] = f"Bearer {ctx.bearer_token}"
    return headers


class IotListDevicesTool:
    name = "iot.list_devices"
    description = "查询当前租户权限范围内的 IoT 设备列表（支持关键字与在线状态筛选）"
    required_permission = "iot:device:read"
    risk_level = "LOW"
    requires_hitl = False
    timeout_seconds = 10.0
    input_schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "keyword": {"type": "string", "description": "设备编码或名称关键字"},
            "status": {"type": "string", "description": "ONLINE | OFFLINE | ALARM"},
            "page_size": {"type": "integer", "minimum": 1, "maximum": 50},
        },
    }

    def __init__(self, base_url: str | None = None) -> None:
        self._base_url = (base_url or os.getenv("IOT_SERVICE_URL", "http://iot-service:8002")).rstrip("/")

    async def execute(self, args: dict[str, Any], ctx: ToolExecContext) -> dict[str, Any]:
        params = {"page": 1, "page_size": int(args.get("page_size") or 10)}
        if args.get("keyword"):
            params["keyword"] = str(args["keyword"])
        if args.get("status"):
            params["status"] = str(args["status"])
        async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
            resp = await client.get(
                f"{self._base_url}/api/v1/iot/devices",
                params=params,
                headers=_build_forward_headers(ctx),
            )
            if resp.status_code >= 400:
                return {"error": f"iot-service 返回 {resp.status_code}", "detail": resp.text[:200]}
            return resp.json()


class IotListAlarmsTool:
    name = "iot.list_alarms"
    description = "查询当前租户最近的 IoT 告警遥测记录（支持按设备关键字与指标编码筛选）"
    required_permission = "iot:device:read"
    risk_level = "LOW"
    requires_hitl = False
    timeout_seconds = 10.0
    input_schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "keyword": {"type": "string", "description": "设备编码/名称关键字"},
            "metric_key": {"type": "string", "description": "指标编码，如 temperature"},
            "page_size": {"type": "integer", "minimum": 1, "maximum": 50},
        },
    }

    def __init__(self, base_url: str | None = None) -> None:
        self._base_url = (base_url or os.getenv("IOT_SERVICE_URL", "http://iot-service:8002")).rstrip("/")

    async def execute(self, args: dict[str, Any], ctx: ToolExecContext) -> dict[str, Any]:
        params: dict[str, Any] = {
            "page": 1,
            "page_size": int(args.get("page_size") or 10),
            "alarm_only": "true",
        }
        if args.get("keyword"):
            params["keyword"] = str(args["keyword"])
        if args.get("metric_key"):
            params["metric_key"] = str(args["metric_key"])
        async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
            resp = await client.get(
                f"{self._base_url}/api/v1/iot/telemetry",
                params=params,
                headers=_build_forward_headers(ctx),
            )
            if resp.status_code >= 400:
                return {"error": f"iot-service 返回 {resp.status_code}", "detail": resp.text[:200]}
            return resp.json()
