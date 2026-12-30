"""零依赖内存事件账本（实现 SessionLedger Protocol），用于单测与本地降级。"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from ai_service.core.contracts import EventType, LedgerEvent


class InMemorySessionLedger:
    """严格按 root_tenant_id 隔离的内存 Append-Only 会话账本。"""

    def __init__(self) -> None:
        self._events: dict[str, list[LedgerEvent]] = defaultdict(list)

    async def append(
        self,
        *,
        session_id: str,
        root_tenant_id: str,
        event_type: EventType,
        payload: dict[str, Any],
        trace_id: str,
        tokens: int = 0,
        agent_id: str = "",
        agent_version: str = "",
    ) -> LedgerEvent:
        bucket = self._events[session_id]
        ev = LedgerEvent(
            session_id=session_id,
            seq=len(bucket) + 1,
            root_tenant_id=root_tenant_id,
            event_type=event_type,
            payload=payload,
            trace_id=trace_id,
            agent_id=agent_id,
            agent_version=agent_version,
            tokens=tokens,
        )
        bucket.append(ev)
        return ev

    async def list_events(
        self,
        *,
        session_id: str,
        root_tenant_id: str,
        limit: int = 200,
    ) -> list[LedgerEvent]:
        rows = [e for e in self._events.get(session_id, []) if e.root_tenant_id == root_tenant_id]
        return rows[-limit:]
