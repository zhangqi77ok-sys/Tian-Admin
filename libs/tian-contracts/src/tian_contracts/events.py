"""Canonical domain event envelopes and cross-service subject constants."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class EventSubjects:
    """Canonical NATS / Kafka subjects shared across all microservices."""

    CONFIG_CHANGED = "tian.config.changed"
    STORAGE_POLICY_CHANGED = "tian.storage.policy.changed"
    PLUGIN_STATE_CHANGED = "tian.plugin.state.changed"
    AUTHZ_VERSION_BUMPED = "tian.authz.version.bumped"
    USER_OFFBOARDED = "tian.iam.user.offboarded"
    FORM_RECORD_SUBMITTED = "tian.form.record.submitted"
    FORM_RECORD_UPDATED = "tian.form.record.updated"
    WORKFLOW_INSTANCE_STARTED = "tian.workflow.instance.started"
    WORKFLOW_INSTANCE_FINISHED = "tian.workflow.instance.finished"
    WORKFLOW_TASK_ASSIGNED = "tian.workflow.task.assigned"
    IOT_ALARM_TRIGGERED = "tian.iot.alarm.triggered"
    AI_HITL_REQUESTED = "tian.ai.hitl.requested"
    AI_HITL_RESOLVED = "tian.ai.hitl.resolved"
    SCHEDULER_JOB_TRIGGERED = "tian.scheduler.job.triggered"
    EXPORT_JOB_COMPLETED = "tian.worker.export.completed"


class DomainEventEnvelope(BaseModel):
    """Immutable cross-service domain event envelope with idempotency & tracing metadata."""

    model_config = ConfigDict(frozen=True)

    event_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    subject: str
    root_tenant_id: str
    tenant_id: str
    actor_id: str | None = None
    source_service: str = "unknown"
    payload: dict[str, Any] = Field(default_factory=dict)
    occurred_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    trace_id: str | None = None
    span_id: str | None = None
    schema_version: int = 1
