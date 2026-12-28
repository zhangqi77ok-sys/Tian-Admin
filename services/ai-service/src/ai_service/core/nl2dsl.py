"""L0 纯内核 NL2DSL（Ontology 本体建模 + DSL 严格校验 + 确定性参数化 SQL 编译器）。

严格遵循微内核分层：零 fastapi / sqlalchemy / httpx / redis 依赖。

安全铁律（编译期纵深防御）：
1. 大模型只能输出受限 JSON DSL（entity / metrics / dimensions / filters / time_range / order_by / limit）；
2. 所有实体名、指标名、维度名、操作符必须命中 Ontology 白名单，杜绝表/列幻觉与 SQL 注入；
3. 强制校验 `entity.required_permission`，无权即拒；
4. 强制注入 `tenant_column = :root_tenant_id`（即使调用方未传过滤条件，也绝不可能跨租户）；
5. 所有过滤值一律走参数绑定（`:p_0`, `:p_1`, ...），绝不拼接用户/模型字符串进 SQL；
6. 强制限制 `1 <= limit <= max_limit`（默认上限 200），杜绝全表拖库与 OOM。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

ALLOWED_FILTER_OPS = frozenset({"eq", "neq", "gt", "gte", "lt", "lte", "in", "contains"})
ALLOWED_ORDER_DIRS = frozenset({"asc", "desc"})
ALLOWED_TIME_RANGES = frozenset({"today", "last_24h", "last_7d", "last_30d", "last_90d", "all"})


class DslValidationError(ValueError):
    """DSL 结构、白名单或安全策略校验失败时抛出。"""


@dataclass(frozen=True)
class MetricDef:
    """Ontology 指标定义（业务口径唯一真理源，避免口径漂移）。"""

    name: str
    label: str
    sql_expr: str  # 由管理员在 Ontology 中预定义的聚合表达式，如 "COUNT(*)"
    description: str = ""


@dataclass(frozen=True)
class DimensionDef:
    """Ontology 维度定义（可用于 GROUP BY / WHERE / ORDER BY）。"""

    name: str
    label: str
    sql_column: str  # 物理列名或受控表达式
    data_type: str = "string"  # "string" | "number" | "datetime"
    filterable: bool = True
    description: str = ""


@dataclass(frozen=True)
class EntitySchema:
    """Ontology 业务实体定义（映射逻辑实体 → 物理只读视图/表 + 强制租户列）。"""

    name: str
    label: str
    table_name: str
    description: str
    tenant_column: str = "root_tenant_id"
    time_column: str | None = "created_at"
    required_permission: str = ""
    metrics: tuple[MetricDef, ...] = ()
    dimensions: tuple[DimensionDef, ...] = ()
    max_limit: int = 200

    def metric_map(self) -> dict[str, MetricDef]:
        return {m.name: m for m in self.metrics}

    def dimension_map(self) -> dict[str, DimensionDef]:
        return {d.name: d for d in self.dimensions}

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "label": self.label,
            "table_name": self.table_name,
            "description": self.description,
            "tenant_column": self.tenant_column,
            "time_column": self.time_column,
            "required_permission": self.required_permission,
            "max_limit": self.max_limit,
            "metrics": [
                {"name": m.name, "label": m.label, "sql_expr": m.sql_expr, "description": m.description}
                for m in self.metrics
            ],
            "dimensions": [
                {
                    "name": d.name,
                    "label": d.label,
                    "sql_column": d.sql_column,
                    "data_type": d.data_type,
                    "filterable": d.filterable,
                    "description": d.description,
                }
                for d in self.dimensions
            ],
        }


@dataclass(frozen=True)
class DslFilter:
    field: str
    op: str
    value: Any


@dataclass(frozen=True)
class DslOrderBy:
    field: str
    direction: str = "desc"


@dataclass(frozen=True)
class DslQuery:
    entity: str
    metrics: tuple[str, ...]
    dimensions: tuple[str, ...] = ()
    filters: tuple[DslFilter, ...] = ()
    time_range: str = "last_7d"
    order_by: tuple[DslOrderBy, ...] = ()
    limit: int = 50


@dataclass(frozen=True)
class CompiledQuery:
    """确定性编译器产出：SQL 模板 + 绑定参数字典（可直接送入只读 PG / DuckDB）。"""

    entity: str
    sql: str
    params: dict[str, Any]
    selected_columns: tuple[str, ...]
    tenant_injected: bool = True
    read_only: bool = True


class OntologyRegistry:
    """业务本体（Ontology）注册中心：统一管理实体、指标口径与维度白名单。"""

    def __init__(self) -> None:
        self._entities: dict[str, EntitySchema] = {}

    def register(self, entity: EntitySchema) -> OntologyRegistry:
        self._entities[entity.name] = entity
        return self

    def get(self, name: str) -> EntitySchema | None:
        return self._entities.get(name)

    def list_entities(self) -> list[EntitySchema]:
        return list(self._entities.values())

    def export_prompt_summary(self) -> str:
        """导出简洁的 Ontology 摘要，供 Lead / DataAgent 在推理时精准填写 DSL JSON。"""
        lines: list[str] = []
        for e in self._entities.values():
            m_str = ", ".join(f"{m.name}({m.label})" for m in e.metrics)
            d_str = ", ".join(f"{d.name}({d.label})" for d in e.dimensions)
            lines.append(f"- entity=`{e.name}`（{e.label}）：指标=[{m_str}]；维度=[{d_str}]")
        return "\n".join(lines)


def validate_dsl_query(
    raw: dict[str, Any],
    registry: OntologyRegistry,
    *,
    user_permissions: frozenset[str] = frozenset(),  # 默认无权限，须由快照显式传入
) -> tuple[DslQuery, EntitySchema]:
    """严格校验模型/用户传入的 DSL JSON，返回强类型 DslQuery 与命中的 EntitySchema。"""
    if not isinstance(raw, dict):
        raise DslValidationError("DSL 必须是 JSON 对象")

    entity_name = str(raw.get("entity") or "").strip()
    if not entity_name:
        raise DslValidationError("缺少必填字段: entity")

    entity = registry.get(entity_name)
    if entity is None:
        raise DslValidationError(f"未知业务实体: {entity_name}（不在 Ontology 白名单内）")

    # 权限校验
    if entity.required_permission and "*" not in user_permissions and entity.required_permission not in user_permissions:
        raise DslValidationError(f"无权访问实体 {entity_name}，需要权限: {entity.required_permission}")

    metric_map = entity.metric_map()
    dim_map = entity.dimension_map()

    raw_metrics = raw.get("metrics") or []
    if not isinstance(raw_metrics, list) or not raw_metrics:
        raise DslValidationError("metrics 至少需要指定一个合法指标")
    metrics: list[str] = []
    for m in raw_metrics:
        m_name = str(m).strip()
        if m_name not in metric_map:
            valid = ", ".join(metric_map.keys())
            raise DslValidationError(f"实体 {entity_name} 不存在指标: {m_name}（合法指标: {valid}）")
        if m_name not in metrics:
            metrics.append(m_name)

    raw_dims = raw.get("dimensions") or []
    if not isinstance(raw_dims, list):
        raise DslValidationError("dimensions 必须是字符串数组")
    dims: list[str] = []
    for d in raw_dims:
        d_name = str(d).strip()
        if d_name not in dim_map:
            valid_d = ", ".join(dim_map.keys())
            raise DslValidationError(f"实体 {entity_name} 不存在维度: {d_name}（合法维度: {valid_d}）")
        if d_name not in dims:
            dims.append(d_name)

    raw_filters = raw.get("filters") or []
    if not isinstance(raw_filters, list):
        raise DslValidationError("filters 必须是对象数组")
    filters: list[DslFilter] = []
    for f in raw_filters:
        if not isinstance(f, dict):
            raise DslValidationError("每个 filter 必须是对象 {field, op, value}")
        f_field = str(f.get("field") or "").strip()
        f_op = str(f.get("op") or "eq").strip().lower()
        if f_field not in dim_map:
            valid_f = ", ".join(k for k, v in dim_map.items() if v.filterable)
            raise DslValidationError(f"过滤字段不在白名单内: {f_field}（合法过滤字段: {valid_f}）")
        if not dim_map[f_field].filterable:
            raise DslValidationError(f"字段不允许过滤: {f_field}")
        if f_op not in ALLOWED_FILTER_OPS:
            raise DslValidationError(f"不支持的过滤操作符: {f_op}")
        val = f.get("value")
        if f_op == "in" and (not isinstance(val, list) or len(val) == 0 or len(val) > 50):
            raise DslValidationError("in 操作符的 value 必须是 1~50 项的非空数组")
        filters.append(DslFilter(field=f_field, op=f_op, value=val))

    time_range = str(raw.get("time_range") or "last_7d").strip().lower()
    if time_range not in ALLOWED_TIME_RANGES:
        raise DslValidationError(f"不支持的时间范围: {time_range}")

    raw_order = raw.get("order_by") or []
    if not isinstance(raw_order, list):
        raise DslValidationError("order_by 必须是对象数组")
    allowed_order_fields = set(metrics) | set(dims)
    orders: list[DslOrderBy] = []
    for ob in raw_order:
        if not isinstance(ob, dict):
            raise DslValidationError("order_by 元素必须是对象 {field, dir}")
        o_field = str(ob.get("field") or "").strip()
        o_dir = str(ob.get("dir") or ob.get("direction") or "desc").strip().lower()
        if o_field not in allowed_order_fields:
            raise DslValidationError(f"排序字段必须在本次查询的 metrics/dimensions 内: {o_field}")
        if o_dir not in ALLOWED_ORDER_DIRS:
            raise DslValidationError(f"排序方向仅支持 asc/desc: {o_dir}")
        orders.append(DslOrderBy(field=o_field, direction=o_dir))

    # 强制裁剪 limit，杜绝大模型请求 limit=999999 拖垮数据库
    try:
        raw_limit = int(raw.get("limit") if raw.get("limit") is not None else 50)
    except (TypeError, ValueError) as exc:
        raise DslValidationError("limit 必须是整数") from exc
    safe_limit = max(1, min(raw_limit, max(1, entity.max_limit)))

    return (
        DslQuery(
            entity=entity_name,
            metrics=tuple(metrics),
            dimensions=tuple(dims),
            filters=tuple(filters),
            time_range=time_range,
            order_by=tuple(orders),
            limit=safe_limit,
        ),
        entity,
    )


def _resolve_time_bounds(time_range: str, now: datetime | None = None) -> datetime | None:
    ref = now or datetime.now(UTC)
    if time_range == "today":
        return ref.replace(hour=0, minute=0, second=0, microsecond=0)
    if time_range == "last_24h":
        return ref - timedelta(hours=24)
    if time_range == "last_7d":
        return ref - timedelta(days=7)
    if time_range == "last_30d":
        return ref - timedelta(days=30)
    if time_range == "last_90d":
        return ref - timedelta(days=90)
    return None


def compile_dsl_to_sql(
    query: DslQuery,
    entity: EntitySchema,
    *,
    root_tenant_id: str,
    now: datetime | None = None,
) -> CompiledQuery:
    """确定性编译 DslQuery → 100% 参数化只读 SELECT SQL（强制注入租户隔离）。"""
    if not root_tenant_id:
        raise DslValidationError("缺少租户上下文 root_tenant_id，已拒绝编译")

    metric_map = entity.metric_map()
    dim_map = entity.dimension_map()

    select_parts: list[str] = []
    selected_cols: list[str] = []
    group_by_parts: list[str] = []

    for d_name in query.dimensions:
        d = dim_map[d_name]
        select_parts.append(f"{d.sql_column} AS {d.name}")
        selected_cols.append(d.name)
        group_by_parts.append(d.sql_column)

    for m_name in query.metrics:
        m = metric_map[m_name]
        select_parts.append(f"{m.sql_expr} AS {m.name}")
        selected_cols.append(m.name)

    # 强制第一条 WHERE 谓词永远为租户隔离条件，绝不依赖调用方传入
    params: dict[str, Any] = {"root_tenant_id": root_tenant_id}
    where_parts: list[str] = [f"{entity.tenant_column} = :root_tenant_id"]

    # 时间范围谓词
    if entity.time_column and query.time_range != "all":
        start_ts = _resolve_time_bounds(query.time_range, now=now)
        if start_ts is not None:
            params["time_start"] = start_ts.isoformat()
            where_parts.append(f"{entity.time_column} >= :time_start")

    # 参数化业务过滤条件（绝不拼接原始值）
    for idx, flt in enumerate(query.filters):
        col = dim_map[flt.field].sql_column
        pname = f"p_{idx}"
        if flt.op == "eq":
            where_parts.append(f"{col} = :{pname}")
            params[pname] = flt.value
        elif flt.op == "neq":
            where_parts.append(f"{col} != :{pname}")
            params[pname] = flt.value
        elif flt.op == "gt":
            where_parts.append(f"{col} > :{pname}")
            params[pname] = flt.value
        elif flt.op == "gte":
            where_parts.append(f"{col} >= :{pname}")
            params[pname] = flt.value
        elif flt.op == "lt":
            where_parts.append(f"{col} < :{pname}")
            params[pname] = flt.value
        elif flt.op == "lte":
            where_parts.append(f"{col} <= :{pname}")
            params[pname] = flt.value
        elif flt.op == "contains":
            where_parts.append(f"{col} ILIKE :{pname}")
            params[pname] = f"%{flt.value}%"
        elif flt.op == "in":
            placeholders: list[str] = []
            for j, item in enumerate(flt.value):
                jp = f"{pname}_{j}"
                placeholders.append(f":{jp}")
                params[jp] = item
            where_parts.append(f"{col} IN ({', '.join(placeholders)})")

    sql_lines = [
        f"SELECT {', '.join(select_parts)}",
        f"FROM {entity.table_name}",
        f"WHERE {' AND '.join(where_parts)}",
    ]
    if group_by_parts:
        sql_lines.append(f"GROUP BY {', '.join(group_by_parts)}")
    if query.order_by:
        ord_expr = ", ".join(f"{o.field} {o.direction.upper()}" for o in query.order_by)
        sql_lines.append(f"ORDER BY {ord_expr}")

    params["row_limit"] = query.limit
    sql_lines.append("LIMIT :row_limit")

    return CompiledQuery(
        entity=entity.name,
        sql="\n".join(sql_lines),
        params=params,
        selected_columns=tuple(selected_cols),
        tenant_injected=True,
        read_only=True,
    )
