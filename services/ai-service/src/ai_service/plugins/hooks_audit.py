"""轻量生命周期审计 Hook（实现 LifecycleHook Protocol）。

记录每次运行与工具调用摘要，便于排查、合规追责与后续对接 NATS/Prometheus。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ai_service.core.contracts import RunState


@dataclass
class AuditRecord:
    session_id: str
    trace_id: str
    root_tenant_id: str
    user_id: str
    steps: int
    total_tokens: int
    halted_reason: str | None
    hitl_ticket_id: str | None
    tools_used: list[str] = field(default_factory=list)


class InMemoryAuditHook:
    """进程内审计记录 Hook（生产环境可替换为写 PG `ai_tool_audit_logs` + NATS 的同类 Hook）。"""

    id = "audit-settlement"

    def __init__(self) -> None:
        self.records: list[AuditRecord] = []
        self._run_tools: dict[str, list[str]] = {}

    async def on_before_run(self, state: RunState) -> None:
        self._run_tools[state.ctx.trace_id] = []

    async def on_after_tool(
        self,
        tool_name: str,
        args: dict[str, Any],
        result: dict[str, Any],
        state: RunState,
    ) -> dict[str, Any]:
        self._run_tools.setdefault(state.ctx.trace_id, []).append(tool_name)
        return result

    async def on_after_run(self, state: RunState) -> None:
        used = self._run_tools.pop(state.ctx.trace_id, [])
        self.records.append(
            AuditRecord(
                session_id=state.session_id,
                trace_id=state.ctx.trace_id,
                root_tenant_id=state.ctx.root_tenant_id,
                user_id=state.ctx.user_id,
                steps=state.step,
                total_tokens=state.total_tokens,
                halted_reason=state.halted_reason,
                hitl_ticket_id=state.hitl_ticket_id,
                tools_used=used,
            )
        )
