"""RLS 改 fail-closed 并扩到全部带 root_tenant_id 的表。

此前 0007 的策略有三个洞，RLS 形同摆设：
- app.system_bypass 未设置时 coalesce(..., 'true') 默认放行，
  任何漏设 GUC 的连接都能读全表；
- allow_subtree_read=true 时全表放行，子树读被放大成跨集团读；
- 没有 FORCE，表属主连接绕过策略。
且只覆盖 8 张表，用户/租户/角色等核心表不在内。

本迁移：全部带 root_tenant_id 的表 ENABLE + FORCE RLS，策略只认
显式 system_bypass='true'（平台超管/SYSTEM/系统路径由监听器写）
或 root 与当前集团一致；GUC 未设置、为空一律不放行，root 为空的
行只对系统路径可见。无 root 列的关联表（iam_user_roles 等）与
全局表（字典/菜单/权限目录）不在本迁移内，靠应用层守卫，后续
单独一轮用父表 EXISTS 策略收口。

注意：超级用户连接仍绕过 RLS（含 FORCE），应用服务必须以非超级
用户角色连库 RLS 才真正生效，见 README 安全说明。

Revision ID: 20261228_0008
Revises: 20261225_0007
Create Date: 2026-12-28 15:40:00+08:00
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "20261228_0008"
down_revision: str | None = "20261225_0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# 全部带 root_tenant_id 列的 IAM 表（与 ORM 元数据一致，测试守卫防漂移）
RLS_TABLES = (
    "iam_api_keys",
    "iam_audit_logs",
    "iam_data_deny_rules",
    "iam_delegations",
    "iam_departments",
    "iam_positions",
    "iam_refresh_sessions",
    "iam_roles",
    "iam_site_grids",
    "iam_sod_rules",
    "iam_stored_files",
    "iam_tenants",
    "iam_user_perm_versions",
    "iam_users",
    "sys_form_definitions",
    "sys_form_records",
    "wf_definitions",
    "wf_instances",
    "wf_tasks",
)

# 0007 已覆盖的表，downgrade 时恢复其旧策略而非直接关 RLS
_LEGACY_TABLES = (
    "sys_form_definitions",
    "sys_form_records",
    "wf_definitions",
    "wf_instances",
    "wf_tasks",
    "iam_stored_files",
    "iam_audit_logs",
    "iam_data_deny_rules",
)

# fail-closed 谓词：未设 GUC（NULL/空串）一律不放行；
# 子树读不出现在谓词里——本集团子树本就被 root 相等覆盖。
POLICY_PREDICATE = (
    "current_setting('app.system_bypass', true) = 'true' "
    "OR root_tenant_id = nullif(current_setting('app.current_root_tenant_id', true), '')"
)

_LEGACY_PREDICATE = (
    "coalesce(current_setting('app.system_bypass', true), 'true') = 'true' "
    "OR coalesce(current_setting('app.allow_subtree_read', true), 'false') = 'true' "
    "OR root_tenant_id IS NULL "
    "OR root_tenant_id = current_setting('app.current_root_tenant_id', true)"
)


def upgrade_statements() -> list[str]:
    """生成 upgrade 的全部 SQL（抽出便于测试逐条核对谓词与 FORCE）。"""
    statements: list[str] = []
    for table in RLS_TABLES:
        statements.append(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;")
        statements.append(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY;")
        statements.append(f"DROP POLICY IF EXISTS p_tenant_isolation ON {table};")
        statements.append(
            f"CREATE POLICY p_tenant_isolation ON {table} "
            f"USING ({POLICY_PREDICATE}) WITH CHECK ({POLICY_PREDICATE});"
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
    for table in RLS_TABLES:
        op.execute(f"DROP POLICY IF EXISTS p_tenant_isolation ON {table};")
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY;")
        if table in _LEGACY_TABLES:
            op.execute(
                f"CREATE POLICY p_tenant_isolation ON {table} "
                f"USING ({_LEGACY_PREDICATE}) WITH CHECK ({_LEGACY_PREDICATE});"
            )
        else:
            op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY;")
