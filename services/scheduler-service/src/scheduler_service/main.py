"""FastAPI application for scheduler-service: distributed lease-locked Cron & multi-tenant fan-out."""

from __future__ import annotations

import json
import os
import time
import uuid
from collections import deque
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any, Protocol, runtime_checkable

from fastapi import FastAPI, HTTPException, Query, status
from pydantic import BaseModel, Field
from tian_auth_sdk.service_auth import install_service_auth
from tian_contracts.events import DomainEventEnvelope, EventSubjects
from tian_contracts.scheduler import JobRunStatus, JobTriggerType, ScheduledJobSpec, TenantFanoutBatch
from tian_kernel.messaging import EventBroker, build_event_broker
from tian_kernel.observability import FastORJSONResponse, attach_kernel_probes, configure_structured_logging


@runtime_checkable
class DistributedLeaseLock(Protocol):
    """Distributed lease lock preventing duplicate Cron firing across multi-replica pods."""

    async def acquire(self, lock_key: str, owner_id: str, ttl_seconds: float) -> bool: ...

    async def release(self, lock_key: str, owner_id: str) -> None: ...


class InMemoryLeaseLock:
    """Zero-Docker lease lock simulating Valkey SET NX PX semantics."""

    def __init__(self) -> None:
        self._locks: dict[str, tuple[str, float]] = {}

    async def acquire(self, lock_key: str, owner_id: str, ttl_seconds: float) -> bool:
        now = time.monotonic()
        existing = self._locks.get(lock_key)
        if existing is not None and existing[1] > now and existing[0] != owner_id:
            return False
        self._locks[lock_key] = (owner_id, now + ttl_seconds)
        return True

    async def release(self, lock_key: str, owner_id: str) -> None:
        existing = self._locks.get(lock_key)
        if existing is not None and existing[0] == owner_id:
            self._locks.pop(lock_key, None)


class ValkeyLeaseLock:
    """Valkey/Redis SET NX PX distributed lease lock for multi-replica scheduler pods."""

    def __init__(self, redis_client: Any) -> None:
        self._redis = redis_client

    async def acquire(self, lock_key: str, owner_id: str, ttl_seconds: float) -> bool:
        ttl_ms = max(1000, int(ttl_seconds * 1000))
        res = await self._redis.set(lock_key, owner_id, nx=True, px=ttl_ms)
        return bool(res)

    async def release(self, lock_key: str, owner_id: str) -> None:
        val = await self._redis.get(lock_key)
        if val is not None and (val.decode("utf-8") if isinstance(val, bytes) else str(val)) == owner_id:
            await self._redis.delete(lock_key)


class JobCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    tenant_id: str | None = None
    trigger_type: JobTriggerType = JobTriggerType.CRON
    cron_expr: str | None = "0 * * * *"
    interval_seconds: int | None = None
    task_name: str = Field(min_length=1, max_length=128)
    payload: dict[str, Any] = Field(default_factory=dict)
    fanout_all_tenants: bool = False
    fanout_batch_size: int = Field(default=100, ge=1, le=5000)
    enabled: bool = True


class JobTriggerRequest(BaseModel):
    replica_id: str = "scheduler-replica-1"
    slot_key: str | None = None
    active_tenant_ids: list[str] = Field(default_factory=list)


class JobRunAudit(BaseModel):
    run_id: str
    job_id: str
    replica_id: str
    status: JobRunStatus
    batches_dispatched: int = 0
    tenants_dispatched: int = 0
    started_at: datetime
    finished_at: datetime | None = None
    error: str | None = None


def create_scheduler_app(
    *,
    broker: EventBroker | None = None,
    lease_lock: DistributedLeaseLock | None = None,
    valkey_url: str | None = None,
) -> FastAPI:
    configure_structured_logging("scheduler-service")
    event_broker: EventBroker = broker or build_event_broker()
    resolved_valkey = valkey_url if valkey_url is not None else os.getenv("VALKEY_URL", "").strip()
    valkey_client: Any = None
    if resolved_valkey:
        try:
            import redis.asyncio as aioredis

            valkey_client = aioredis.from_url(resolved_valkey, decode_responses=True)
        except Exception:
            valkey_client = None

    lock: DistributedLeaseLock = lease_lock or (
        ValkeyLeaseLock(valkey_client) if valkey_client is not None else InMemoryLeaseLock()
    )
    jobs: dict[str, ScheduledJobSpec] = {}
    runs: deque[JobRunAudit] = deque(maxlen=1000)
    dispatched_batches: deque[TenantFanoutBatch] = deque(maxlen=1000)

    async def _persist_job(spec: ScheduledJobSpec) -> None:
        if valkey_client is not None:
            try:
                await valkey_client.hset("tian:scheduler:jobs", spec.job_id, spec.model_dump_json())
            except Exception:
                pass

    async def _persist_run(audit: JobRunAudit) -> None:
        if valkey_client is not None:
            try:
                await valkey_client.lpush("tian:scheduler:runs", audit.model_dump_json())
                await valkey_client.ltrim("tian:scheduler:runs", 0, 999)
            except Exception:
                pass

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        if valkey_client is not None:
            try:
                raw_jobs = await valkey_client.hgetall("tian:scheduler:jobs")
                for jid, raw in raw_jobs.items():
                    jobs[jid] = ScheduledJobSpec.model_validate_json(raw)
                raw_runs = await valkey_client.lrange("tian:scheduler:runs", 0, 999)
                for raw in reversed(raw_runs):
                    runs.append(JobRunAudit.model_validate_json(raw))
            except Exception:
                pass
        try:
            yield
        finally:
            if valkey_client is not None:
                try:
                    await valkey_client.aclose()
                except Exception:
                    pass

    app = FastAPI(
        title="Tian-Admin v2 Distributed Scheduler Service",
        version="0.3.0",
        default_response_class=FastORJSONResponse,
        lifespan=lifespan,
    )
    install_service_auth(app)
    app.state.broker = event_broker
    app.state.jobs = jobs
    app.state.runs = runs
    app.state.dispatched_batches = dispatched_batches

    async def _ready() -> bool:
        return True

    attach_kernel_probes(app, service_name="scheduler-service", readiness_checks={"scheduler": _ready})

    @app.post("/api/v1/scheduler/jobs", status_code=status.HTTP_201_CREATED)
    async def create_job(body: JobCreateRequest) -> dict[str, Any]:
        job_id = str(uuid.uuid4())
        spec = ScheduledJobSpec(
            job_id=job_id,
            name=body.name,
            tenant_id=body.tenant_id,
            trigger_type=body.trigger_type,
            cron_expr=body.cron_expr,
            interval_seconds=body.interval_seconds,
            task_name=body.task_name,
            payload=body.payload,
            fanout_all_tenants=body.fanout_all_tenants,
            fanout_batch_size=body.fanout_batch_size,
            enabled=body.enabled,
        )
        jobs[job_id] = spec
        await _persist_job(spec)
        return spec.model_dump(mode="json")

    @app.get("/api/v1/scheduler/jobs")
    async def list_jobs(enabled_only: bool = Query(default=False)) -> list[dict[str, Any]]:
        items = list(jobs.values())
        if enabled_only:
            items = [j for j in items if j.enabled]
        return [j.model_dump(mode="json") for j in items]

    @app.post("/api/v1/scheduler/jobs/{job_id}/toggle")
    async def toggle_job(job_id: str, enabled: bool = Query(...)) -> dict[str, Any]:
        spec = jobs.get(job_id)
        if spec is None:
            raise HTTPException(status_code=404, detail="Scheduled job not found.")
        updated = spec.model_copy(update={"enabled": enabled})
        jobs[job_id] = updated
        await _persist_job(updated)
        return updated.model_dump(mode="json")

    @app.post("/api/v1/scheduler/jobs/{job_id}/trigger")
    async def trigger_job(job_id: str, body: JobTriggerRequest) -> dict[str, Any]:
        """Fire a scheduled job with distributed lease lock & multi-tenant fan-out."""
        spec = jobs.get(job_id)
        if spec is None:
            raise HTTPException(status_code=404, detail="Scheduled job not found.")
        if not spec.enabled:
            raise HTTPException(status_code=409, detail="Scheduled job is disabled.")

        run_id = str(uuid.uuid4())
        slot = body.slot_key or datetime.now(UTC).strftime("%Y%m%d%H%M")
        lock_key = f"sched:lock:{job_id}:{slot}"
        acquired = await lock.acquire(lock_key, body.replica_id, ttl_seconds=60.0)
        if not acquired:
            audit = JobRunAudit(
                run_id=run_id,
                job_id=job_id,
                replica_id=body.replica_id,
                status=JobRunStatus.SKIPPED_LOCKED,
                started_at=datetime.now(UTC),
                finished_at=datetime.now(UTC),
            )
            runs.append(audit)
            await _persist_run(audit)
            return audit.model_dump(mode="json")

        started = datetime.now(UTC)
        batches_count = 0
        tenants_count = 0

        if spec.fanout_all_tenants and body.active_tenant_ids:
            batch_size = spec.fanout_batch_size
            for idx in range(0, len(body.active_tenant_ids), batch_size):
                chunk = body.active_tenant_ids[idx : idx + batch_size]
                batch = TenantFanoutBatch(
                    run_id=run_id,
                    job_id=job_id,
                    task_name=spec.task_name,
                    batch_index=batches_count,
                    tenant_ids=chunk,
                    payload=spec.payload,
                )
                dispatched_batches.append(batch)
                batches_count += 1
                tenants_count += len(chunk)
                await event_broker.publish(
                    DomainEventEnvelope(
                        subject=EventSubjects.SCHEDULER_JOB_TRIGGERED,
                        root_tenant_id="global",
                        tenant_id="global",
                        source_service="scheduler-service",
                        payload=batch.model_dump(mode="json"),
                    )
                )
        else:
            target_tid = spec.tenant_id or "global"
            batch = TenantFanoutBatch(
                run_id=run_id,
                job_id=job_id,
                task_name=spec.task_name,
                batch_index=0,
                tenant_ids=[target_tid],
                payload=spec.payload,
            )
            dispatched_batches.append(batch)
            batches_count = 1
            tenants_count = 1
            await event_broker.publish(
                DomainEventEnvelope(
                    subject=EventSubjects.SCHEDULER_JOB_TRIGGERED,
                    root_tenant_id=target_tid,
                    tenant_id=target_tid,
                    source_service="scheduler-service",
                    payload=batch.model_dump(mode="json"),
                )
            )

        audit = JobRunAudit(
            run_id=run_id,
            job_id=job_id,
            replica_id=body.replica_id,
            status=JobRunStatus.SUCCEEDED,
            batches_dispatched=batches_count,
            tenants_dispatched=tenants_count,
            started_at=started,
            finished_at=datetime.now(UTC),
        )
        runs.append(audit)
        await _persist_run(audit)
        return audit.model_dump(mode="json")

    @app.get("/api/v1/scheduler/runs")
    async def list_runs(job_id: str | None = Query(default=None)) -> list[dict[str, Any]]:
        filtered = [r for r in runs if job_id is None or r.job_id == job_id]
        return [r.model_dump(mode="json") for r in reversed(filtered)]

    return app
