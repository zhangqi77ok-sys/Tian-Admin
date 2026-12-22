"""Request-scoped multi-tenant execution context backed by ContextVar."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from enum import StrEnum

from pydantic import BaseModel, ConfigDict


class ActorType(StrEnum):
    """Identity category of the caller executing an operation."""

    HUMAN = "HUMAN"
    AI_AGENT = "AI_AGENT"
    IOT = "IOT"
    SYSTEM = "SYSTEM"


class SecurityContextMissingError(RuntimeError):
    """Raised when a tenant-protected operation executes without an active TenantContext."""


class TenantContext(BaseModel):
    """Immutable security & sharding context propagated across every request and task."""

    model_config = ConfigDict(frozen=True)

    user_id: str
    actor_tenant_id: str
    effective_tenant_id: str
    root_tenant_id: str
    effective_tenant_path: str
    db_shard_key: str
    perm_version: int
    trace_id: str
    actor_type: ActorType = ActorType.HUMAN
    allow_subtree_read: bool = False
    write_tenant_id: str | None = None
    acting_on_behalf_of: str | None = None
    agent_tool_ceiling: list[str] | None = None

    @property
    def effective_write_tenant_id(self) -> str:
        """Return the concrete tenant ID targeted by write operations."""
        return self.write_tenant_id or self.effective_tenant_id


_tenant_context_var: ContextVar[TenantContext | None] = ContextVar(
    "ehs_tenant_context",
    default=None,
)
_trace_context_hook: Callable[[TenantContext], None] | None = None


def set_trace_context_hook(hook: Callable[[TenantContext], None] | None) -> None:
    """Register an internal callback notified whenever a TenantContext is bound."""
    global _trace_context_hook
    _trace_context_hook = hook


def get_tenant_context() -> TenantContext | None:
    """Return the active TenantContext for the current async task, or None."""
    return _tenant_context_var.get()


def require_tenant_context() -> TenantContext:
    """Return the active TenantContext or raise SecurityContextMissingError."""
    ctx = _tenant_context_var.get()
    if ctx is None:
        raise SecurityContextMissingError(
            "TenantContext is required for this operation but none is bound in ContextVar."
        )
    return ctx


@contextmanager
def tenant_context_scope(ctx: TenantContext | None) -> Iterator[TenantContext | None]:
    """Bind a TenantContext for the duration of a block and restore the previous value on exit."""
    token = _tenant_context_var.set(ctx)
    if ctx is not None and _trace_context_hook is not None:
        _trace_context_hook(ctx)
    try:
        yield ctx
    finally:
        _tenant_context_var.reset(token)
