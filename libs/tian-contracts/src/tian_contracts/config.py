"""Distributed hot-reload configuration contracts (Global -> Service -> Tenant)."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class ConfigScope(StrEnum):
    """Three-tier configuration inheritance scope."""

    GLOBAL = "GLOBAL"
    SERVICE = "SERVICE"
    TENANT = "TENANT"


class ConfigEntry(BaseModel):
    """Versioned configuration record stored in the control plane."""

    model_config = ConfigDict(frozen=True)

    namespace: str = Field(min_length=1, max_length=64)
    key: str = Field(min_length=1, max_length=128)
    scope: ConfigScope = ConfigScope.GLOBAL
    scope_id: str = "global"
    value: Any
    version: int = 1
    updated_by: str = "system"
    reason: str = ""
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class ConfigChangeEvent(BaseModel):
    """Broadcast payload emitted when any dynamic configuration changes."""

    model_config = ConfigDict(frozen=True)

    namespace: str
    key: str
    scope: ConfigScope
    scope_id: str
    version: int
    deleted: bool = False
    changed_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
