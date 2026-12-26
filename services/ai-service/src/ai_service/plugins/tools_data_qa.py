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
