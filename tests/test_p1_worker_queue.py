"""P1：租户公平队列必须有界、有配额、幂等，失败可重试并进死信。

此前 TenantFairQueue 无界：单个租户可无限入队撑爆进程内存（吵闹邻居
还能把其他租户的任务挤出内存），重复投递会重复执行，处理失败的任务
出队即丢失、无重试无死信。
"""

from __future__ import annotations

import pytest
from async_worker.worker import QueueFullError, TenantFairQueue


def test_per_tenant_quota_and_global_bound_reject_with_backpressure() -> None:
    q = TenantFairQueue(max_pending=5, per_tenant_quota=3)
    for i in range(3):
        q.enqueue("t_noisy", "export", {"i": i})
    # 单租户配额满：继续入队必须被拒（背压），不能无界增长。
    with pytest.raises(QueueFullError):
        q.enqueue("t_noisy", "export", {"i": 99})
    # 其他租户不受吵闹邻居影响，仍可入队到全局上限。
    q.enqueue("t_quiet", "export", {})
    q.enqueue("t_quiet2", "export", {})
    with pytest.raises(QueueFullError):
        q.enqueue("t_quiet3", "export", {})
    assert q.pending_count() == 5


def test_idempotency_key_dedupes_pending_inflight_and_completed() -> None:
    q = TenantFairQueue()
    first = q.enqueue("t_a", "export", {"i": 1}, idempotency_key="job-1")
    again = q.enqueue("t_a", "export", {"i": 1}, idempotency_key="job-1")
    assert again.task_id == first.task_id
    assert q.pending_count() == 1
    # 同键不同租户互不影响。
    other = q.enqueue("t_b", "export", {"i": 1}, idempotency_key="job-1")
    assert other.task_id != first.task_id

    task = q.dequeue()
    assert task is not None and task.task_id == first.task_id
    # 处理中重复投递仍去重。
    assert q.enqueue("t_a", "export", {}, idempotency_key="job-1").task_id == first.task_id
    q.ack(task.task_id)
    # 已完成重复投递仍去重（至少在幂等记录保留期内）。
    assert q.enqueue("t_a", "export", {}, idempotency_key="job-1").task_id == first.task_id
    assert q.pending_count() == 1  # 只剩 t_b 的任务


def test_nack_retries_then_dead_letters_and_ack_frees_quota() -> None:
    q = TenantFairQueue(max_pending=2, per_tenant_quota=2, max_attempts=3)
    q.enqueue("t_a", "export", {"i": 1})
    q.enqueue("t_a", "export", {"i": 2})

    # 出队未确认仍占配额，不能靠反复出队绕过上限。
    task = q.dequeue()
    assert task is not None
    with pytest.raises(QueueFullError):
        q.enqueue("t_a", "export", {"i": 3})

    # 失败两次重试回队（排到本租户队尾，不堵后续任务），第三次进死信。
    q.nack(task.task_id, error="boom-1")
    second = q.dequeue()
    assert second is not None and second.payload == {"i": 2}
    q.ack(second.task_id)
    retry = q.dequeue()
    assert retry is not None and retry.task_id == task.task_id and retry.attempts == 1
    q.nack(retry.task_id, error="boom-2")
    retry2 = q.dequeue()
    assert retry2 is not None and retry2.attempts == 2
    q.nack(retry2.task_id, error="boom-3")

    assert q.pending_count() == 0
    dead = q.dead_letters()
    assert len(dead) == 1
    assert dead[0].task.task_id == task.task_id
    assert dead[0].task.attempts == 3
    assert dead[0].error == "boom-3"
    # 死信后配额释放，可入队新任务；未知 task_id 的 ack/nack 不报错。
    q.enqueue("t_a", "export", {"i": 4})
    q.ack("不存在的-id")
    q.nack("不存在的-id", error="x")


def test_invalid_limits_rejected_at_construction() -> None:
    with pytest.raises(ValueError):
        TenantFairQueue(max_pending=0)
    with pytest.raises(ValueError):
        TenantFairQueue(per_tenant_quota=0)
    with pytest.raises(ValueError):
        TenantFairQueue(max_attempts=0)
