"""租户公平任务队列、流式 CSV 导出与 RAG 文档切分组件。

队列为单进程内组件：有界容量与单租户配额提供背压（满时快速拒绝，
不无界吃内存），幂等键防重复投递重复执行，ack/nack 提供重试与死信。
跨进程分发仍须外部队列（NATS/Valkey），本组件负责进程内的公平调度
与失败处置语义，接入方在出队后必须 ack 或 nack，否则任务一直占配额。
"""

from __future__ import annotations

import csv
import io
import threading
import uuid
from collections import OrderedDict, deque
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from typing import Any


class QueueFullError(Exception):
    """队列已达全局上限或单租户配额，调用方应稍后重试或降级。"""


@dataclass(frozen=True)
class WorkerTask:
    """绑定到具体租户的异步任务；attempts 为已失败次数。"""

    task_id: str
    tenant_id: str
    task_name: str
    payload: dict[str, Any] = field(default_factory=dict)
    attempts: int = 0
    idempotency_key: str | None = None


@dataclass(frozen=True)
class DeadLetter:
    """重试耗尽的任务及其最后一次失败原因，供人工排查与重放。"""

    task: WorkerTask
    error: str


class TenantFairQueue:
    """按租户轮询的公平队列：有界、单租户配额、幂等去重、重试与死信。

    - 背压：全局 max_pending 与单租户 per_tenant_quota 均计入排队中与
      处理中（已出队未 ack/nack）的任务，超限抛 QueueFullError，
      单个吵闹租户既撑不爆内存也挤不掉其他租户的配额。
    - 幂等：同一租户同一 idempotency_key 在排队/处理中/已完成保留期内
      重复入队返回原任务，不重复执行；已完成记录按
      idempotency_capacity 做 LRU 淘汰，淘汰后同键可再次入队。
    - 失败处置：nack 把任务排回本租户队尾重试（不堵后续任务），
      失败次数达到 max_attempts 后进死信（有界保留最近
      dead_letter_capacity 条），配额随之释放。
    """

    def __init__(
        self,
        *,
        max_pending: int = 10_000,
        per_tenant_quota: int = 1_000,
        max_attempts: int = 3,
        dead_letter_capacity: int = 1_000,
        idempotency_capacity: int = 10_000,
    ) -> None:
        for name, value in (
            ("max_pending", max_pending),
            ("per_tenant_quota", per_tenant_quota),
            ("max_attempts", max_attempts),
            ("dead_letter_capacity", dead_letter_capacity),
            ("idempotency_capacity", idempotency_capacity),
        ):
            if value < 1:
                raise ValueError(f"{name} 必须为正整数，收到 {value}")
        self._max_pending = max_pending
        self._per_tenant_quota = per_tenant_quota
        self._max_attempts = max_attempts
        self._idempotency_capacity = idempotency_capacity
        self._lock = threading.RLock()
        self._tenant_queues: dict[str, deque[WorkerTask]] = {}
        self._active_order: deque[str] = deque()
        self._active_set: set[str] = set()
        self._inflight: dict[str, WorkerTask] = {}
        self._tenant_load: dict[str, int] = {}
        self._total_load = 0
        self._queued_total = 0
        self._active_keys: dict[tuple[str, str], WorkerTask] = {}
        self._finished_keys: OrderedDict[tuple[str, str], WorkerTask] = OrderedDict()
        self._dead_letters: deque[DeadLetter] = deque(maxlen=dead_letter_capacity)

    def enqueue(
        self,
        tenant_id: str,
        task_name: str,
        payload: dict[str, Any] | None = None,
        *,
        idempotency_key: str | None = None,
    ) -> WorkerTask:
        with self._lock:
            if idempotency_key is not None:
                key = (tenant_id, idempotency_key)
                existing = self._active_keys.get(key)
                if existing is not None:
                    return existing
                finished = self._finished_keys.get(key)
                if finished is not None:
                    self._finished_keys.move_to_end(key)
                    return finished
            if self._tenant_load.get(tenant_id, 0) >= self._per_tenant_quota:
                raise QueueFullError(f"租户 {tenant_id} 已达单租户配额 {self._per_tenant_quota}")
            if self._total_load >= self._max_pending:
                raise QueueFullError(f"队列已达全局上限 {self._max_pending}")
            task = WorkerTask(
                task_id=str(uuid.uuid4()),
                tenant_id=tenant_id,
                task_name=task_name,
                payload=dict(payload or {}),
                idempotency_key=idempotency_key,
            )
            self._append_locked(task)
            self._tenant_load[tenant_id] = self._tenant_load.get(tenant_id, 0) + 1
            self._total_load += 1
            if idempotency_key is not None:
                self._active_keys[(tenant_id, idempotency_key)] = task
            return task

    def dequeue(self) -> WorkerTask | None:
        """按租户严格轮询取一个任务；取走后须 ack 或 nack。"""
        with self._lock:
            while self._active_order:
                tid = self._active_order.popleft()
                self._active_set.discard(tid)
                q = self._tenant_queues.get(tid)
                if not q:
                    self._tenant_queues.pop(tid, None)
                    continue
                task = q.popleft()
                self._queued_total -= 1
                if q:
                    self._active_order.append(tid)
                    self._active_set.add(tid)
                else:
                    self._tenant_queues.pop(tid, None)
                self._inflight[task.task_id] = task
                return task
            return None

    def ack(self, task_id: str) -> bool:
        """确认任务处理成功，释放配额；未知 id 返回 False 不报错。"""
        with self._lock:
            task = self._inflight.pop(task_id, None)
            if task is None:
                return False
            self._release_locked(task)
            self._finish_key_locked(task)
            return True

    def nack(self, task_id: str, *, error: str = "") -> bool:
        """确认任务处理失败：未耗尽重试则排回本租户队尾，否则进死信。"""
        with self._lock:
            task = self._inflight.pop(task_id, None)
            if task is None:
                return False
            failed = replace(task, attempts=task.attempts + 1)
            if failed.attempts >= self._max_attempts:
                self._dead_letters.append(DeadLetter(task=failed, error=error))
                self._release_locked(failed)
                self._finish_key_locked(failed)
            else:
                self._append_locked(failed)
                if failed.idempotency_key is not None:
                    self._active_keys[(failed.tenant_id, failed.idempotency_key)] = failed
            return True

    def pending_count(self) -> int:
        """排队中（未出队）的任务数；处理中任务见 inflight_count。"""
        with self._lock:
            return self._queued_total

    def inflight_count(self) -> int:
        """已出队但尚未 ack/nack 的任务数。"""
        with self._lock:
            return len(self._inflight)

    def dead_letters(self) -> list[DeadLetter]:
        """死信快照（旧到新），最多保留构造时给定的容量。"""
        with self._lock:
            return list(self._dead_letters)

    def _append_locked(self, task: WorkerTask) -> None:
        q = self._tenant_queues.get(task.tenant_id)
        if q is None:
            q = deque()
            self._tenant_queues[task.tenant_id] = q
        q.append(task)
        self._queued_total += 1
        if task.tenant_id not in self._active_set:
            self._active_order.append(task.tenant_id)
            self._active_set.add(task.tenant_id)

    def _release_locked(self, task: WorkerTask) -> None:
        remaining = self._tenant_load.get(task.tenant_id, 0) - 1
        if remaining > 0:
            self._tenant_load[task.tenant_id] = remaining
        else:
            self._tenant_load.pop(task.tenant_id, None)
        self._total_load -= 1

    def _finish_key_locked(self, task: WorkerTask) -> None:
        if task.idempotency_key is None:
            return
        key = (task.tenant_id, task.idempotency_key)
        self._active_keys.pop(key, None)
        self._finished_keys[key] = task
        self._finished_keys.move_to_end(key)
        while len(self._finished_keys) > self._idempotency_capacity:
            self._finished_keys.popitem(last=False)


def stream_export_csv(records: Iterable[dict[str, Any]], columns: list[str]) -> bytes:
    """把动态表单记录流式写成带 UTF-8 BOM 的 CSV 字节，不加载 ORM 实体。"""
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=columns, extrasaction="ignore")
    writer.writeheader()
    for row in records:
        writer.writerow({col: row.get(col, "") for col in columns})
    return buf.getvalue().encode("utf-8-sig")


def chunk_text_for_rag(text: str, *, chunk_size: int = 400, overlap: int = 50) -> list[str]:
    """把表单/附件文本切成带重叠的片段，供多租户 RAG 入库。"""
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
