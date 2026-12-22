"""PostgreSQL Row-Level Security (RLS) transaction GUC injection and context enforcement."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any
from weakref import WeakSet

from sqlalchemy import event, text
from sqlalchemy.engine import Connection, Engine

from tian_auth_sdk.context import SecurityContextMissingError, require_tenant_context

_system_bypass_var: ContextVar[bool] = ContextVar("ehs_rls_system_bypass", default=False)
_attached_engines: WeakSet[Engine] = WeakSet()

_PG_SET_RLS_SQL = text(
    """
    SELECT
        set_config('app.system_bypass', 'false', true),
        set_config('app.current_tenant_id', :tenant_id, true),
        set_config('app.current_root_tenant_id', :root_tenant_id, true),
        set_config('app.current_tenant_path', :tenant_path, true),
        set_config('app.allow_subtree_read', :allow_subtree_read, true),
        set_config('app.current_user_id', :user_id, true)
    """
)
_PG_SET_BYPASS_SQL = text("SELECT set_config('app.system_bypass', 'true', true)")


def is_system_bypass_active() -> bool:
    """Return True if the current async task is explicitly inside system_bypass_scope()."""
    return _system_bypass_var.get()


@contextmanager
def system_bypass_scope() -> Iterator[None]:
    """Explicitly bypass RLS TenantContext enforcement for migrations, DDL, or system bootstrap."""
    token = _system_bypass_var.set(True)
    try:
        yield
    finally:
        _system_bypass_var.reset(token)


def attach_pg_rls_listener(sync_engine: Engine | Any) -> None:
    """Attach a transaction-start RLS listener onto a SQLAlchemy Engine (or AsyncEngine).

    On every transaction begin:
    - If `system_bypass_scope()` is active, returns immediately.
    - Otherwise calls `require_tenant_context()`, raising `SecurityContextMissingError` if absent.
    - On PostgreSQL dialects, injects transaction-local `set_config('app.current_*', ..., true)` GUCs.
    - On SQLite dialects, executes no SQL while still strictly enforcing `TenantContext` presence.
    """
    target: Engine = getattr(sync_engine, "sync_engine", sync_engine)
    if target in _attached_engines:
        return

    @event.listens_for(target, "begin")
    def _inject_rls_context(conn: Connection) -> None:
        if is_system_bypass_active():
            if conn.dialect.name == "postgresql":
                conn.execute(_PG_SET_BYPASS_SQL)
            return

        ctx = require_tenant_context()
        if conn.dialect.name == "postgresql":
            conn.execute(
                _PG_SET_RLS_SQL,
                {
                    "tenant_id": ctx.effective_tenant_id,
                    "root_tenant_id": ctx.root_tenant_id,
                    "tenant_path": ctx.effective_tenant_path,
                    "allow_subtree_read": "true" if ctx.allow_subtree_read else "false",
                    "user_id": ctx.user_id,
                },
            )

    _attached_engines.add(target)


__all__ = [
    "SecurityContextMissingError",
    "attach_pg_rls_listener",
    "is_system_bypass_active",
    "system_bypass_scope",
]
