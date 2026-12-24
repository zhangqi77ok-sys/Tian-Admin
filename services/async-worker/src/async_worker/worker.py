"""Tenant-fair round-robin task queue, streaming CSV/JSON export worker, and RAG document chunker."""

from __future__ import annotations

import csv
import io
import uuid
from collections import deque
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class WorkerTask:
    """Queued async task scoped to a specific tenant."""

    task_id: str
    tenant_id: str
    task_name: str
    payload: dict[str, Any] = field(default_factory=dict)


class TenantFairQueue:
    """Per-tenant round-robin fair queue preventing noisy-neighbor starvation across 10,000+ tenants."""

    def __init__(self) -> None:
        self._tenant_queues: dict[str, deque[WorkerTask]] = {}
        self._active_order: deque[str] = deque()

    def enqueue(self, tenant_id: str, task_name: str, payload: dict[str, Any] | None = None) -> WorkerTask:
        task = WorkerTask(
            task_id=str(uuid.uuid4()),
            tenant_id=tenant_id,
            task_name=task_name,
            payload=dict(payload or {}),
        )
        if tenant_id not in self._tenant_queues:
            self._tenant_queues[tenant_id] = deque()
            self._active_order.append(tenant_id)
        self._tenant_queues[tenant_id].append(task)
        return task

    def dequeue(self) -> WorkerTask | None:
        """Pop one task using strict round-robin fairness across all active tenants."""
        while self._active_order:
            tid = self._active_order.popleft()
            q = self._tenant_queues.get(tid)
            if not q:
                self._tenant_queues.pop(tid, None)
                continue
            task = q.popleft()
            if q:
                self._active_order.append(tid)
            else:
                self._tenant_queues.pop(tid, None)
            return task
        return None

    def pending_count(self) -> int:
        return sum(len(q) for q in self._tenant_queues.values())


def stream_export_csv(records: Iterable[dict[str, Any]], columns: list[str]) -> bytes:
    """Stream arbitrary dynamic form records into UTF-8 BOM CSV bytes without loading ORM entities."""
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=columns, extrasaction="ignore")
    writer.writeheader()
    for row in records:
        writer.writerow({col: row.get(col, "") for col in columns})
    return buf.getvalue().encode("utf-8-sig")


def chunk_text_for_rag(text: str, *, chunk_size: int = 400, overlap: int = 50) -> list[str]:
    """Split form/attachment text into overlapping chunks for multi-tenant RAG ingestion."""
    cleaned = " ".join(text.split())
    if not cleaned:
        return []
    if len(cleaned) <= chunk_size:
        return [cleaned]
    chunks: list[str] = []
    start = 0
    step = max(1, chunk_size - overlap)
    while start < len(cleaned):
        piece = cleaned[start : start + chunk_size].strip()
        if piece:
            chunks.append(piece)
        if start + chunk_size >= len(cleaned):
            break
        start += step
    return chunks
