"""Cross-service Dynamic Form contracts (elastic index slots & Outbox events)."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class FormIndexMapping(BaseModel):
    """Maps dynamic form field keys to indexed physical slot columns (str_1..10, num_1..5, dt_1..5)."""

    model_config = ConfigDict(frozen=True)

    str_slots: dict[str, str] = Field(default_factory=dict)  # e.g. {"str_1": "city", "str_2": "priority"}
    num_slots: dict[str, str] = Field(default_factory=dict)  # e.g. {"num_1": "amount"}
    dt_slots: dict[str, str] = Field(default_factory=dict)  # e.g. {"dt_1": "due_date"}


class FormRecordSubmittedPayload(BaseModel):
    """Event payload emitted when a form record is submitted for approval or indexing."""

    model_config = ConfigDict(frozen=True)

    record_id: str
    record_no: str
    tenant_id: str
    root_tenant_id: str
    form_key: str
    form_version: int
    title: str
    reporter_id: str
    start_workflow: bool = False
    wf_key: str | None = None
    form_data: dict[str, Any] = Field(default_factory=dict)
