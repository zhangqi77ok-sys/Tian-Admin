"""L1 NL2DSL 查询引擎适配器（实现 QueryEnginePlugin Protocol）。

内置 Tian-Admin 四个核心业务域的默认 Ontology 语义本体：
- `iot_alarm`（物联告警分析）
- `iot_device`（物联设备台账）
- `form_record`（动态表单单据）
- `iam_user`（用户与组织统计）

生产环境可注入只读 Async SQL 执行器（PG READ ONLY + RLS）；未注入执行器时，
安全返回经过 AST/白名单校验的编译结果与参数快照（方便预览与联调）。
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from ai_service.core.contracts import QueryResult, ToolExecContext
from ai_service.core.nl2dsl import (
    CompiledQuery,
    DimensionDef,
    EntitySchema,
    MetricDef,
    OntologyRegistry,
    compile_dsl_to_sql,
    validate_dsl_query,
)

SqlExecutor = Callable[[CompiledQuery, ToolExecContext], Awaitable[list[dict[str, Any]]]]


def build_default_ontology() -> OntologyRegistry:
    reg = OntologyRegistry()

    reg.register(
        EntitySchema(
            name="iot_alarm",
            label="物联告警",
            table_name="v_iot_alarms_ro",
            description="设备实时与历史告警记录（只读视图）",
            tenant_column="root_tenant_id",
            time_column="created_at",
            required_permission="iot:alarm:read",
            metrics=(
                MetricDef("alarm_count", "告警总数", "COUNT(*)", "符合条件的告警事件条数"),
                MetricDef(
                    "unhandled_count",
                    "未处理告警数",
                    "COUNT(*) FILTER (WHERE status = 'OPEN')",
                    "尚未处置关闭的告警数",
                ),
            ),
            dimensions=(
                DimensionDef("severity", "告警等级", "severity", "string"),
                DimensionDef("status", "处置状态", "status", "string"),
                DimensionDef("device_name", "设备名称", "device_name", "string"),
                DimensionDef("product_key", "产品标识", "product_key", "string"),
                DimensionDef("day", "日期", "DATE(created_at)", "datetime", filterable=False),
            ),
        )
    )

    reg.register(
        EntitySchema(
            name="iot_device",
            label="物联设备",
            table_name="v_iot_devices_ro",
            description="设备台账与在线状态（只读视图）",
            tenant_column="root_tenant_id",
            time_column="created_at",
            required_permission="iot:device:read",
            metrics=(
                MetricDef("device_count", "设备总数", "COUNT(*)"),
                MetricDef("online_count", "在线设备数", "COUNT(*) FILTER (WHERE status = 'ONLINE')"),
                MetricDef("offline_count", "离线设备数", "COUNT(*) FILTER (WHERE status = 'OFFLINE')"),
            ),
            dimensions=(
                DimensionDef("status", "在线状态", "status", "string"),
                DimensionDef("product_key", "产品标识", "product_key", "string"),
                DimensionDef("protocol_type", "接入协议", "protocol_type", "string"),
                DimensionDef("site_name", "所属站点", "site_name", "string"),
                DimensionDef("day", "日期", "DATE(created_at)", "datetime", filterable=False),
            ),
        )
    )

    reg.register(
        EntitySchema(
            name="form_record",
            label="动态表单单据",
            table_name="v_form_records_ro",
            description="低代码动态表单提交与审批状态统计",
            tenant_column="root_tenant_id",
            time_column="created_at",
            required_permission="forms:record:read",
            metrics=(
                MetricDef("record_count", "单据总数", "COUNT(*)"),
                MetricDef("approved_count", "已通过数", "COUNT(*) FILTER (WHERE biz_status = 'APPROVED')"),
                MetricDef("pending_count", "审批中数", "COUNT(*) FILTER (WHERE biz_status = 'IN_REVIEW')"),
            ),
            dimensions=(
                DimensionDef("form_key", "表单编码", "form_key", "string"),
                DimensionDef("biz_status", "单据状态", "biz_status", "string"),
                DimensionDef("day", "提交日期", "DATE(created_at)", "datetime", filterable=False),
            ),
        )
    )

    reg.register(
        EntitySchema(
            name="iam_user",
            label="平台用户",
            table_name="v_iam_users_ro",
            description="租户内用户账号与活跃状态统计（不含密码/密钥字段）",
            tenant_column="root_tenant_id",
            time_column="created_at",
            required_permission="iam:user:read",
            metrics=(
                MetricDef("user_count", "用户总数", "COUNT(*)"),
                MetricDef("active_count", "启用用户数", "COUNT(*) FILTER (WHERE status = 'ACTIVE')"),
            ),
            dimensions=(
                DimensionDef("status", "账号状态", "status", "string"),
                DimensionDef("dept_name", "所属部门", "dept_name", "string"),
                DimensionDef("day", "日期", "DATE(created_at)", "datetime", filterable=False),
            ),
        )
    )

    return reg


class Nl2DslQueryEngine:
    """基于 Ontology + 参数化编译器的安全问数引擎（满足 QueryEnginePlugin Protocol）。"""

    id = "nl2dsl-engine"

    def __init__(
        self,
        *,
        ontology: OntologyRegistry | None = None,
        sql_executor: SqlExecutor | None = None,
    ) -> None:
        self.ontology = ontology or build_default_ontology()
        self._sql_executor = sql_executor

    async def execute_dsl(
        self,
        *,
        raw_dsl: dict[str, Any],
        ctx: ToolExecContext,
    ) -> tuple[CompiledQuery, QueryResult]:
        """校验 DSL → 编译为参数化只读 SQL（强注入租户隔离）→ 可选执行并返回 QueryResult。"""
        query, entity = validate_dsl_query(
            raw_dsl,
            self.ontology,
            user_permissions=ctx.permissions,
        )
        compiled = compile_dsl_to_sql(
            query,
            entity,
            root_tenant_id=ctx.root_tenant_id,
        )

        if self._sql_executor is not None:
            rows = await self._sql_executor(compiled, ctx)
            summary = f"已安全执行 NL2DSL 查询（实体 {entity.label}），返回 {len(rows)} 行。"
        else:
            rows = []
            summary = (
                f"已完成 NL2DSL 校验与参数化编译（实体 {entity.label}，已强制注入 "
                f"{entity.tenant_column} = :root_tenant_id，只读 LIMIT {query.limit}）。"
                "当前服务尚未直连只读分析库，已输出可审计 SQL 与绑定参数。"
            )

        result = QueryResult(
            sql_or_dsl=compiled.sql,
            columns=list(compiled.selected_columns),
            rows=rows,
            row_count=len(rows),
            summary=summary,
            truncated=len(rows) >= query.limit,
        )
        return compiled, result

    async def run_readonly_query(
        self,
        *,
        question: str,
        ctx: ToolExecContext,
        max_rows: int = 50,
    ) -> QueryResult:
        """满足 QueryEnginePlugin 通用契约：默认映射到最匹配的 Ontology 实体并执行安全查询。"""
        q_low = question.lower()
        if any(k in q_low for k in ("设备", "device", "在线", "离线")):
            entity = "iot_device"
            metrics = ["device_count", "online_count"]
            dims = ["status"]
        elif any(k in q_low for k in ("表单", "form", "单据", "审批")):
            entity = "form_record"
            metrics = ["record_count", "approved_count"]
            dims = ["biz_status"]
        elif any(k in q_low for k in ("用户", "user", "账号", "部门")):
            entity = "iam_user"
            metrics = ["user_count", "active_count"]
            dims = ["status"]
        else:
            entity = "iot_alarm"
            metrics = ["alarm_count", "unhandled_count"]
            dims = ["severity"]

        _, res = await self.execute_dsl(
            raw_dsl={
                "entity": entity,
                "metrics": metrics,
                "dimensions": dims,
                "time_range": "last_7d",
                "limit": min(max_rows, 200),
            },
            ctx=ctx,
        )
        return res
