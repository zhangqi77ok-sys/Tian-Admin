"""PostgreSQL 行级安全（RLS）的事务级 GUC 注入与上下文强制。

口径（fail-closed）：
- 普通租户上下文只把本集团 root 写进 GUC，策略据此锁定本集团；
  allow_subtree_read 只表示可读本集团子树，绝不构成跨集团放行。
- 只有平台超级管理员（effective_tenant_path 为 /platform/）与
  SYSTEM 系统上下文才写 system_bypass=true。
- 无上下文时：鉴权开启（默认）直接拒绝开事务；仅当显式
  SERVICE_AUTH_REQUIRED=false 的本地开发模式才放行并写 bypass，
  与中间件的开发 opt-out 口径一致。
- 迁移、种子、bootstrap、登录等无上下文的系统路径必须显式进入
  system_bypass_scope()，不得靠 GUC 未设置时策略默认放行。
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any
from weakref import WeakSet

from sqlalchemy import event, text
from sqlalchemy.engine import Connection, Engine

from tian_auth_sdk.context import (
    ActorType,
    SecurityContextMissingError,
    TenantContext,
    get_tenant_context,
)

_system_bypass_var: ContextVar[bool] = ContextVar("ehs_rls_system_bypass", default=False)
_attached_engines: WeakSet[Engine] = WeakSet()

_PG_SET_RLS_SQL = text(
    """
    SELECT
        set_config('app.system_bypass', :system_bypass, true),
        set_config('app.current_tenant_id', :tenant_id, true),
        set_config('app.current_root_tenant_id', :root_tenant_id, true),
        set_config('app.current_tenant_path', :tenant_path, true),
        set_config('app.allow_subtree_read', :allow_subtree_read, true),
        set_config('app.current_user_id', :user_id, true)
    """
)


def is_system_bypass_active() -> bool:
    """当前任务是否显式处于 system_bypass_scope() 内。"""
    return _system_bypass_var.get()


@contextmanager
def system_bypass_scope() -> Iterator[None]:
    """显式绕过 RLS 租户强制：仅限迁移、DDL、种子、登录等系统路径。"""
    token = _system_bypass_var.set(True)
    try:
        yield
    finally:
        _system_bypass_var.reset(token)


def rls_guc_params(ctx: TenantContext) -> dict[str, str]:
    """由已验证上下文推导事务级 GUC 参数（全系统唯一推导入口）。

    平台超级管理员与 SYSTEM 上下文跨集团执行，写 bypass；其余
    一律 bypass=false 并锁定本集团 root，子树读不放大到其他集团。
    """
    is_platform = ctx.effective_tenant_path.strip("/") == "platform"
    bypass = is_platform or ctx.actor_type == ActorType.SYSTEM
    return {
        "system_bypass": "true" if bypass else "false",
        "tenant_id": ctx.effective_tenant_id,
        "root_tenant_id": ctx.root_tenant_id,
        "tenant_path": ctx.effective_tenant_path,
        "allow_subtree_read": "true" if ctx.allow_subtree_read else "false",
        "user_id": ctx.user_id,
    }


def _bypass_params() -> dict[str, str]:
    """系统路径的 GUC：bypass=true 且清空租户维度，避免残留上一事务的值。"""
    return {
        "system_bypass": "true",
        "tenant_id": "",
        "root_tenant_id": "",
        "tenant_path": "",
        "allow_subtree_read": "false",
        "user_id": "",
    }


def attach_pg_rls_listener(sync_engine: Engine | Any) -> None:
    """给 SQLAlchemy 引擎挂事务开始时的 RLS 监听器（幂等）。

    每个事务开始时按当前上下文写事务级 set_config(..., true)
    （PgBouncer transaction 模式下同样安全）；无上下文且鉴权
    开启时抛 SecurityContextMissingError，事务根本开不起来。
    SQLite 无 RLS，只做同样的上下文强制，保证测试与生产口径一致。
    """
    target: Engine = getattr(sync_engine, "sync_engine", sync_engine)
    if target in _attached_engines:
        return

    @event.listens_for(target, "begin")
    def _inject_rls_context(conn: Connection) -> None:
        if is_system_bypass_active():
            params = _bypass_params()
        else:
            ctx = get_tenant_context()
            if ctx is None:
                # 延迟导入避免与 service_auth 的模块级循环依赖
                from tian_auth_sdk.service_auth import service_auth_required

                if service_auth_required():
                    raise SecurityContextMissingError(
                        "缺少已验证的租户上下文，拒绝开启数据库事务："
                        "系统路径请显式使用 system_bypass_scope()。"
                    )
                # 显式关闭鉴权的本地开发模式：与中间件口径一致放行
                params = _bypass_params()
            else:
                params = rls_guc_params(ctx)
        if conn.dialect.name == "postgresql":
            conn.execute(_PG_SET_RLS_SQL, params)

    _attached_engines.add(target)


__all__ = [
    "SecurityContextMissingError",
    "attach_pg_rls_listener",
    "is_system_bypass_active",
    "rls_guc_params",
    "system_bypass_scope",
]
