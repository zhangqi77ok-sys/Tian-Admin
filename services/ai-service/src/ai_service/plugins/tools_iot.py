"""IoT 业务只读工具插件（严格透传当前用户 Bearer JWT 与 traceparent）。"""

from __future__ import annotations

import os
from typing import Any

import httpx

from ai_service.core.contracts import ToolExecContext


def _build_forward_headers(ctx: ToolExecContext) -> dict[str, str]:
    """构造零信任下游透传请求头：严禁使用超管凭证替代当前用户。

    注意：携带 Bearer JWT 时由下游服务直接解析令牌中的租户/超管作用域，
    避免额外透传 X-Tenant-Id 误将平台超管锁定在默认租户而查不到其他租户设备。
    """
    headers = {"X-Trace-Id": ctx.trace_id}
    if ctx.bearer_token:
        headers["Authorization"] = f"Bearer {ctx.bearer_token}"
    elif ctx.tenant_id:
        headers["X-Tenant-Id"] = ctx.tenant_id
    return headers


class IotListDevicesTool:
    name = "iot.list_devices"
    description = "查询当前租户权限范围内的 IoT 设备静态清单与在线状态（不含历史时序曲线，趋势图请调用 iot.list_telemetry）"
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
        raw_status = str(args.get("status") or "").strip().upper()
        if raw_status and raw_status != "ALL":
            params["status"] = raw_status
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


class IotListTelemetryTool:
    """查询指定设备的真实历史遥测时序数据（温度/湿度/功率/压力等），用于趋势图分析。"""

    name = "iot.list_telemetry"
    description = (
        "查询单个设备或【整体全部设备】的历史遥测时序数据（含温度 temperature、湿度 humidity、功率 power_kw、压力 pressure_kpa 等）。"
        "只要用户要求看「趋势图 / 曲线 / 历史数据 / 整体设备数据趋势 / 某设备数据趋势」，无论是否指定设备编码，都必须优先调用本工具！"
        "查看整体设备趋势时省略 keyword 即可。"
    )
    required_permission = "iot:device:read"
    risk_level = "LOW"
    requires_hitl = False
    timeout_seconds = 10.0
    input_schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "keyword": {"type": "string", "description": "可选：指定设备编码或名称（如 MT-T076-D077）；查整体设备趋势时留空或不传"},
            "metric_key": {"type": "string", "description": "可选指标过滤，如 temperature / humidity / power_kw / pressure_kpa"},
            "page_size": {"type": "integer", "minimum": 1, "maximum": 100},
        },
    }

    def __init__(self, base_url: str | None = None) -> None:
        self._base_url = (base_url or os.getenv("IOT_SERVICE_URL", "http://iot-service:8002")).rstrip("/")

    async def execute(self, args: dict[str, Any], ctx: ToolExecContext) -> dict[str, Any]:
        params: dict[str, Any] = {
            "page": 1,
            "page_size": min(100, max(1, int(args.get("page_size") or 60))),
        }
        raw_kw = str(args.get("keyword") or "").strip()
        # 容错：模型把「整体 / 全部 / 所有 / all」误填入 keyword 时视为查全局，避免查出 0 条
        if raw_kw and raw_kw.lower() not in ("all", "整体", "全部", "所有", "所有设备", "整体设备", "全部设备"):
            params["keyword"] = raw_kw
        if args.get("metric_key"):
            params["metric_key"] = str(args["metric_key"]).strip()
        async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
            resp = await client.get(
                f"{self._base_url}/api/v1/iot/telemetry",
                params=params,
                headers=_build_forward_headers(ctx),
            )
            if resp.status_code >= 400:
                return {"error": f"iot-service 返回 {resp.status_code}", "detail": resp.text[:200]}
            data = resp.json()

        # 按时间升序聚合为 metric_key -> [{time, value}]；若点数过多则等步长采样，避免回填被截断
        items = list(data.get("items") or [])
        items_asc = sorted(items, key=lambda x: str(x.get("recorded_at") or ""))
        grouped: dict[str, list[dict[str, Any]]] = {}
        for row in items_asc:
            mk = str(row.get("metric_key") or "unknown")
            ts = str(row.get("recorded_at") or "")
            short_ts = ts[5:16].replace("T", " ") if len(ts) >= 16 else ts
            try:
                val: Any = float(row.get("metric_value"))
            except (TypeError, ValueError):
                val = row.get("metric_value")
            grouped.setdefault(mk, []).append({"time": short_ts, "value": val, "unit": row.get("unit") or ""})

        # 每指标最多保留 20 个均匀采样点，保证完整 JSON 回填不截断且图表清晰
        sampled: dict[str, list[dict[str, Any]]] = {}
        for mk, pts in grouped.items():
            if len(pts) > 20:
                step = len(pts) / 20
                sampled[mk] = [pts[min(int(i * step), len(pts) - 1)] for i in range(20)]
            else:
                sampled[mk] = pts

        return {
            "total": data.get("total", len(items)),
            "returned": len(items),
            "keyword": params.get("keyword") or "整体设备",
            "series_by_metric": sampled,
        }
