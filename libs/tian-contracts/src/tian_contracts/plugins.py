"""Three-tier hot-pluggable microkernel plugin contracts."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class PluginTier(StrEnum):
    """Isolation tier for a platform plugin."""

    L1_SPI = "L1_SPI"
    L2_MODULE = "L2_MODULE"
    L3_SANDBOX = "L3_SANDBOX"


class PluginStatus(StrEnum):
    """Runtime lifecycle status of a registered plugin."""

    INSTALLED = "INSTALLED"
    ENABLED = "ENABLED"
    DISABLED = "DISABLED"
    ERROR = "ERROR"


class PluginRouteSpec(BaseModel):
    """Gateway route declaration contributed by an L2 vertical module plugin."""

    model_config = ConfigDict(frozen=True)

    prefix: str
    upstream_service: str
    upstream_port: int = 8000
    strip_prefix: bool = False


class PluginMenuSpec(BaseModel):
    """Navigation menu declaration contributed by an L2 module plugin."""

    model_config = ConfigDict(frozen=True)

    code: str
    title: str
    path: str
    icon: str = "puzzle"
    perm_code: str | None = None
    parent_code: str | None = None
    sort_order: int = 100


class PluginManifest(BaseModel):
    """Declarative manifest for hot-registering a plugin into the microkernel."""

    model_config = ConfigDict(frozen=True)

    plugin_id: str = Field(min_length=2, max_length=64)
    name: str = Field(min_length=1, max_length=128)
    version: str = Field(default="1.0.0", max_length=32)
    tier: PluginTier = PluginTier.L2_MODULE
    spi_category: str | None = None
    description: str = ""
    routes: list[PluginRouteSpec] = Field(default_factory=list)
    menus: list[PluginMenuSpec] = Field(default_factory=list)
    permissions: list[str] = Field(default_factory=list)
    subscribed_subjects: list[str] = Field(default_factory=list)
    config_schema: dict[str, Any] = Field(default_factory=dict)
    status: PluginStatus = PluginStatus.ENABLED
    registered_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
