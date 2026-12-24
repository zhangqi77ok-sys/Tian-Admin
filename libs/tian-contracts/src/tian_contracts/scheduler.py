"""Distributed cron scheduler and multi-tenant fan-out contracts."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class JobTriggerType(StrEnum):
    """Trigger mechanism for a scheduled job."""

    CRON = "CRON"
    INTERVAL = "INTERVAL"
    ONE_SHOT = "ONE_SHOT"


class JobRunStatus(StrEnum):
    """Execution status for a scheduled job run."""

    PENDING = "PENDING"
    RUNNING = "RUNNING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    SKIPPED_LOCKED = "SKIPPED_LOCKED"


class ScheduledJobSpec(BaseModel):
    """Declarative distributed scheduled job specification."""

    model_config = ConfigDict(frozen=True)

    job_id: str
    name: str
    tenant_id: str | None = None
    trigger_type: JobTriggerType = JobTriggerType.CRON
    cron_expr: str | None = None
    interval_seconds: int | None = None
    task_name: str
    payload: dict[str, Any] = Field(default_factory=dict)
    fanout_all_tenants: bool = False
    fanout_batch_size: int = 100
    enabled: bool = True
    max_retries: int = 3
    timeout_seconds: int = 300


class TenantFanoutBatch(BaseModel):
    """A shard batch dispatched to async-worker for parallel tenant execution."""

    model_config = ConfigDict(frozen=True)

    run_id: str
    job_id: str
    task_name: str
    batch_index: int
    tenant_ids: list[str]
    payload: dict[str, Any] = Field(default_factory=dict)
    dispatched_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
