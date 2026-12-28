"""无 root 列的关联表与全局表补 RLS，IAM 全部表覆盖收口。

迁移 0008 只覆盖带 root_tenant_id 的 19 张表，剩下 11 张无 RLS：
- 关联表 6 张（iam_user_roles / iam_role_permissions /
  iam_role_data_scopes / iam_role_menus / iam_tenant_menus /
  iam_user_positions）正是提权链落点：应用层漏写集团过滤或连接
  被借用时，可跨集团读/写角色分配、权限绑定、菜单天花板。
  策略用父表 EXISTS 锁定：全部父表 root 与当前集团一致才放行
  （iam_user_roles 须用户、角色、租户三方同集团，防跨集团拼装）。
- 全局表 5 张（菜单/权限目录/存储配置/字典类型/字典项）无租户
  维度：读须有已验证上下文（system_bypass 或集团 GUC 非空，
  无上下文连接读不到存储渠道的加密密钥列）；菜单、权限目录、
  存储配置的写端点均为平台超管，DB 层写只认 system_bypass。
  字典写权限（iam:dict:*）可授予集团管理员，DB 层无法区分
  持有人，故字典写只要求已验证上下文、权限码仍由应用层守卫。

与 0008 同口径：ENABLE + FORCE，GUC 未设置/为空一律不放行，
子树读不构成放行条件；平台超管/SYSTEM/系统路径经监听器写
system_bypass=true。父表本身已有 RLS，EXISTS 子查询同时受父表
策略约束，显式 root 相等是双保险。

Revision ID: 20261228_0009
Revises: 20261228_0008
Create Date: 2026-12-28 17:40:00+08:00
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "20261228_0009"
down_revision: str | None = "20261228_0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_BYPASS = "current_setting('app.system_bypass', true) = 'true'"
_CURRENT_ROOT = "nullif(current_setting('app.current_root_tenant_id', true), '')"


def _parent_exists(table: str, parent: str, alias: str, fk_column: str) -> str:
    """父表存在且其 root 与当前集团一致（GUC 为空时恒假，fail-closed）。"""
    return (
        f"EXISTS (SELECT 1 FROM {parent} {alias} "
        f"WHERE {alias}.id = {table}.{fk_column} "
        f"AND {alias}.root_tenant_id = {_CURRENT_ROOT})"
    )


def _assoc_predicate(table: str, parents: tuple[tuple[str, str, str], ...]) -> str:
    checks = " AND ".join(
        _parent_exists(table, parent, alias, fk) for parent, alias, fk in parents
    )
    return f"{_BYPASS} OR ({checks})"


# 关联表 → 策略谓词（父表：表名、别名、外键列）
ASSOC_POLICIES: dict[str, str] = {
    "iam_role_permissions": _assoc_predicate(
        "iam_role_permissions", (("iam_roles", "r", "role_id"),)
    ),
    "iam_role_data_scopes": _assoc_predicate(
        "iam_role_data_scopes", (("iam_roles", "r", "role_id"),)
    ),
    "iam_role_menus": _assoc_predicate(
        "iam_role_menus", (("iam_roles", "r", "role_id"),)
    ),
    "iam_user_roles": _assoc_predicate(
        "iam_user_roles",
        (
            ("iam_users", "u", "user_id"),
            ("iam_roles", "r", "role_id"),
            ("iam_tenants", "t", "tenant_id"),
        ),
    ),
    "iam_tenant_menus": _assoc_predicate(
        "iam_tenant_menus", (("iam_tenants", "t", "tenant_id"),)
    ),
    "iam_user_positions": _assoc_predicate(
        "iam_user_positions",
        (("iam_users", "u", "user_id"), ("iam_positions", "p", "position_id")),
    ),
}

# 全局表读：须有已验证上下文（平台/系统 bypass 或任一集团会话）
_GLOBAL_READ = f"{_BYPASS} OR {_CURRENT_ROOT} IS NOT NULL"

# 全局表 → 读/写谓词；字典写可授予集团管理员，只要求已验证上下文
GLOBAL_POLICIES: dict[str, dict[str, str]] = {
    "iam_menus": {"read": _GLOBAL_READ, "write": _BYPASS},
    "iam_permissions": {"read": _GLOBAL_READ, "write": _BYPASS},
    "iam_storage_configs": {"read": _GLOBAL_READ, "write": _BYPASS},
    "iam_dict_types": {"read": _GLOBAL_READ, "write": _GLOBAL_READ},
    "iam_dict_items": {"read": _GLOBAL_READ, "write": _GLOBAL_READ},
}


def upgrade_statements() -> list[str]:
    """生成 upgrade 的全部 SQL（抽出便于测试逐条核对谓词与 FORCE）。"""
    statements: list[str] = []
    for table, predicate in ASSOC_POLICIES.items():
        statements.append(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;")
        statements.append(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY;")
        statements.append(f"DROP POLICY IF EXISTS p_tenant_isolation ON {table};")
        statements.append(
            f"CREATE POLICY p_tenant_isolation ON {table} "
            f"USING ({predicate}) WITH CHECK ({predicate});"
        )
    for table, policy in GLOBAL_POLICIES.items():
        statements.append(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;")
        statements.append(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY;")
        for command in ("select", "insert", "update", "delete"):
            statements.append(f"DROP POLICY IF EXISTS p_global_{command} ON {table};")
        statements.append(
            f"CREATE POLICY p_global_select ON {table} FOR SELECT "
            f"USING ({policy['read']});"
        )
        statements.append(
            f"CREATE POLICY p_global_insert ON {table} FOR INSERT "
            f"WITH CHECK ({policy['write']});"
        )
        statements.append(
            f"CREATE POLICY p_global_update ON {table} FOR UPDATE "
            f"USING ({policy['write']}) WITH CHECK ({policy['write']});"
        )
        statements.append(
            f"CREATE POLICY p_global_delete ON {table} FOR DELETE "
            f"USING ({policy['write']});"
        )
    return statements


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    for statement in upgrade_statements():
        op.execute(statement)


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    for table in ASSOC_POLICIES:
        op.execute(f"DROP POLICY IF EXISTS p_tenant_isolation ON {table};")
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY;")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY;")
    for table in GLOBAL_POLICIES:
        for command in ("select", "insert", "update", "delete"):
            op.execute(f"DROP POLICY IF EXISTS p_global_{command} ON {table};")
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY;")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY;")
