"""问数（Data Q&A / Text-to-SQL）统一工具插件。

架构亮点：
- 本工具只依赖 L0 `QueryEnginePlugin` 契约，完全不耦合 PostgreSQL/ClickHouse/语义指标层；
- 后续接入真实问数引擎时，只需实现 `run_readonly_query()` 并注册进 `HarnessRegistry`，
  即可自动复用当前底座的 OBO 权限校验、敏感字段脱敏、防 Prompt 注入、长度截断与全链路审计。
"""

from __future__ import annotations

from typing import Any

from ai_service.core.contracts import ToolExecContext
from ai_service.core.protocols import QueryEnginePlugin


class DataQaTool:
    """面向大模型的只读问数工具。"""

    name = "data_qa.query"
    description = "根据自然语言问题执行只读数据分析与统计问数（严格受当前租户数据权限限制）"
    required_permission = "data_qa:query"
    risk_level = "MEDIUM"
    requires_hitl = False
    timeout_seconds = 15.0
    input_schema: dict[str, Any] = {
        "type": "object",
        "required": ["question"],
        "properties": {
            "question": {"type": "string", "description": "需要统计或查询的业务问题"},
            "max_rows": {"type": "integer", "minimum": 1, "maximum": 100},
        },
    }

    def __init__(self, engine: QueryEnginePlugin) -> None:
        self._engine = engine

    async def execute(self, args: dict[str, Any], ctx: ToolExecContext) -> dict[str, Any]:
        result = await self._engine.run_readonly_query(
            question=str(args["question"]),
            ctx=ctx,
            max_rows=int(args.get("max_rows") or 50),
        )
        return {
            "sql_or_dsl": result.sql_or_dsl,
            "columns": result.columns,
            "rows": result.rows,
            "row_count": result.row_count,
            "summary": result.summary,
            "truncated": result.truncated,
        }


class DataQueryDslTool:
    """面向大模型的 NL2DSL 受控问数工具（禁止直出原始 SQL，仅接收白名单 JSON DSL）。"""

    name = "data.query_dsl"
    description = (
        "通过结构化 JSON DSL 执行安全只读数据分析（强制 Ontology 白名单、参数化绑定与租户隔离）。"
        "可选实体: iot_alarm / iot_device / form_record / iam_user。"
    )
    required_permission = "data_qa:query"
    risk_level = "LOW"
    requires_hitl = False
    timeout_seconds = 10.0
    input_schema: dict[str, Any] = {
        "type": "object",
        "required": ["entity", "metrics"],
        "properties": {
            "entity": {"type": "string", "description": "Ontology 实体名，如 iot_alarm / iot_device / form_record / iam_user"},
            "metrics": {"type": "array", "items": {"type": "string"}, "description": "指标列表"},
            "dimensions": {"type": "array", "items": {"type": "string"}, "description": "分组维度列表"},
            "filters": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "field": {"type": "string"},
                        "op": {"type": "string", "enum": ["eq", "neq", "gt", "gte", "lt", "lte", "in", "contains"]},
                        "value": {},
                    },
                },
            },
            "time_range": {"type": "string", "enum": ["today", "last_24h", "last_7d", "last_30d", "last_90d", "all"]},
            "order_by": {"type": "array", "items": {"type": "object"}},
            "limit": {"type": "integer", "minimum": 1, "maximum": 200},
        },
    }

    def __init__(self, engine: Any) -> None:
        self._engine = engine
        summary = ""
        if hasattr(engine, "ontology") and hasattr(engine.ontology, "export_prompt_summary"):
            summary = engine.ontology.export_prompt_summary()
        self.description = (
            "用于【统计聚合分析】的安全只读 NL2DSL 工具（查具体设备/告警明细列表请优先用 iot.list_devices / iot.list_alarms，"
            "且不要随意加 status=ONLINE 过滤以免漏掉离线设备）。\n"
            "仅允许使用以下 Ontology 预定义实体/指标/维度（禁止编造字段名）：\n"
            f"{summary}"
        )

    async def execute(self, args: dict[str, Any], ctx: ToolExecContext) -> dict[str, Any]:
        compiled, result = await self._engine.execute_dsl(raw_dsl=args, ctx=ctx)
        return {
            "entity": compiled.entity,
            "compiled_sql": compiled.sql,
            "params": compiled.params,
            "tenant_injected": compiled.tenant_injected,
            "columns": result.columns,
            "rows": result.rows,
            "row_count": result.row_count,
            "summary": result.summary,
        }
