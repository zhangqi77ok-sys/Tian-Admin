"""物化路径子树谓词组件：把「等于锚点或在其子树内」下推到 SQL。

租户、部门、安全网格都用点分物化路径（grp.plant.line）表达层级，
且已有 (root/tenant, path) 复合索引。子树解析若把整棵树查回 Python
再过滤，集团越大每请求搬运的无关行越多；本组件生成可走索引的
路径相等/前缀谓词，只让数据库返回子树行。

注意下划线与百分号是 LIKE 通配符，而路径标签经 sanitize 后大量含
下划线（如 plant_1），前缀匹配必须转义，否则 a_b 会误匹配 axb 的
子节点、跨出子树边界。子节点谓词带点分隔（prefix + ".%"），同名
前缀兄弟（plant 与 plant2）不会误入。
"""

from __future__ import annotations

from sqlalchemy import ColumnElement, or_
from sqlalchemy.orm import InstrumentedAttribute


def subtree_condition(
    path_column: InstrumentedAttribute[str], anchor_path: str
) -> ColumnElement[bool]:
    """生成「路径等于锚点或位于锚点子树内」的 SQL 谓词。"""
    return or_(
        path_column == anchor_path,
        path_column.startswith(f"{anchor_path}.", autoescape=True),
    )


def any_subtree_condition(
    path_column: InstrumentedAttribute[str], anchor_paths: list[str]
) -> ColumnElement[bool]:
    """生成「路径位于任一锚点子树内」的 SQL 谓词（多锚点取并集）。"""
    return or_(*(subtree_condition(path_column, path) for path in anchor_paths))
