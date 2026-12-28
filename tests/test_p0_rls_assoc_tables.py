"""P0：无 root 列的关联表与全局表也要有 RLS，不能只靠应用层守卫。

此前迁移 0008 只覆盖带 root_tenant_id 的 19 张表。关联表
（iam_user_roles 等 6 张）无 RLS：任何拿到应用角色连接、或应用层
漏写集团过滤的查询，都能跨集团读/写角色分配、菜单天花板、岗位
绑定——这正是提权链的落点。全局表（菜单/权限目录/存储配置/字典）
同样无 RLS，低权限会话可直接改菜单与存储渠道（含加密密钥列）。
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
VERSIONS = REPO / "services/iam-service/alembic/versions"


def _load(name: str, filename: str):
    spec = importlib.util.spec_from_file_location(name, VERSIONS / filename)
    assert spec is not None and spec.loader is not None, f"迁移文件不存在：{filename}"
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_rls_covers_every_iam_table() -> None:
    """0008（带 root）+ 0009（关联/全局）必须恰好覆盖全部 ORM 表，无遗漏无重叠。"""
    import iam_service.models  # noqa: F401  # 注册全部模型
    from iam_service.models.base import IAMBase

    m0008 = _load("rls_0008", "20261228_0008_rls_fail_closed.py")
    m0009 = _load("rls_0009", "20261228_0009_rls_assoc_and_global.py")

    all_tables = set(IAMBase.metadata.tables)
    covered_0008 = set(m0008.RLS_TABLES)
    covered_0009 = set(m0009.ASSOC_POLICIES) | set(m0009.GLOBAL_POLICIES)
    assert covered_0008.isdisjoint(covered_0009)
    assert covered_0008 | covered_0009 == all_tables
    assert m0009.down_revision == m0008.revision


def test_assoc_policies_lock_to_parent_root() -> None:
    """关联表策略：bypass 或全部父表 root 与当前集团一致，未设 GUC 不放行。"""
    m0009 = _load("rls_0009", "20261228_0009_rls_assoc_and_global.py")

    # 每张关联表必须校验的父表（提权落点一个不能少）
    expected_parents = {
        "iam_role_permissions": {"iam_roles"},
        "iam_role_data_scopes": {"iam_roles"},
        "iam_role_menus": {"iam_roles"},
        "iam_user_roles": {"iam_users", "iam_roles", "iam_tenants"},
        "iam_tenant_menus": {"iam_tenants"},
        "iam_user_positions": {"iam_users", "iam_positions"},
    }
    assert set(m0009.ASSOC_POLICIES) == set(expected_parents)

    for table, parents in expected_parents.items():
        predicate = m0009.ASSOC_POLICIES[table].lower()
        assert "current_setting('app.system_bypass', true) = 'true'" in predicate, table
        assert "coalesce" not in predicate, table
        assert "allow_subtree_read" not in predicate, table
        for parent in parents:
            assert f"exists (select 1 from {parent}" in predicate, (table, parent)
        # 父表 root 必须与当前集团 GUC 相等，GUC 为空不放行
        assert (
            "root_tenant_id = nullif(current_setting('app.current_root_tenant_id', true), '')"
            in predicate
        ), table


def test_global_policies_read_needs_context_write_restricted() -> None:
    """全局表：读须有已验证上下文（bypass 或集团 GUC）；平台专属表写只认 bypass。

    字典写权限可授予集团管理员（iam:dict:*），DB 层无法区分持有人，
    故字典写只要求已验证上下文、靠应用层权限码把关，须在迁移里写明。
    """
    m0009 = _load("rls_0009", "20261228_0009_rls_assoc_and_global.py")

    assert set(m0009.GLOBAL_POLICIES) == {
        "iam_menus",
        "iam_permissions",
        "iam_storage_configs",
        "iam_dict_types",
        "iam_dict_items",
    }
    for table, policy in m0009.GLOBAL_POLICIES.items():
        read = policy["read"].lower()
        write = policy["write"].lower()
        assert "current_setting('app.system_bypass', true) = 'true'" in read, table
        assert (
            "nullif(current_setting('app.current_root_tenant_id', true), '') is not null"
            in read
        ), table
        assert "coalesce" not in read and "coalesce" not in write, table
        if table.startswith("iam_dict_"):
            # 字典写：已验证上下文即可，权限码由应用层守卫
            assert "is not null" in write, table
        else:
            # 菜单/权限目录/存储配置写端点均为平台超管，DB 层只认 bypass
            assert write == "current_setting('app.system_bypass', true) = 'true'", table


def test_upgrade_statements_force_and_per_command_policies() -> None:
    """upgrade 语句：全部表 ENABLE+FORCE；关联表单策略；全局表按命令分策略。"""
    m0009 = _load("rls_0009", "20261228_0009_rls_assoc_and_global.py")
    statements = m0009.upgrade_statements()
    joined = "\n".join(statements).lower()

    for table in list(m0009.ASSOC_POLICIES) + list(m0009.GLOBAL_POLICIES):
        assert f"alter table {table} enable row level security" in joined, table
        assert f"alter table {table} force row level security" in joined, table

    for table in m0009.ASSOC_POLICIES:
        assert f"create policy p_tenant_isolation on {table}" in joined, table

    for table in m0009.GLOBAL_POLICIES:
        for command in ("select", "insert", "update", "delete"):
            assert (
                f"create policy p_global_{command} on {table} for {command}" in joined
            ), (table, command)
