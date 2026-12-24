"""AI-Native Gateway, Multi-Tenant RAG, MCP Tool OBO, and HITL contracts."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class RiskLevel(StrEnum):
    """Risk classification for MCP tool invocation."""

    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


class ModelRouteSpec(BaseModel):
    """Model provider routing configuration."""

    model_config = ConfigDict(frozen=True)

    route_id: str
    provider: str
    model_name: str
    base_url: str | None = None
    weight: int = 100
    max_tokens: int = 4096
    enabled: bool = True


class TenantTokenQuota(BaseModel):
    """Per-tenant AI token quota policy."""

    model_config = ConfigDict(frozen=True)

    tenant_id: str
    daily_limit: int = 500_000
    monthly_limit: int = 10_000_000
    used_today: int = 0
    used_month: int = 0


class RagChunk(BaseModel):
    """Tenant-isolated RAG vector chunk with mandatory data-scope tags."""

    model_config = ConfigDict(frozen=True)

    chunk_id: str
    tenant_id: str
    root_tenant_id: str
    source_type: str
    source_id: str
    title: str = ""
    content: str
    allowed_dept_ids: list[str] = Field(default_factory=list)
    allowed_roles: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)
    embedding: list[float] = Field(default_factory=list)


class McpToolDefinition(BaseModel):
    """MCP Tool contract exposed to internal/external AI Agents."""

    model_config = ConfigDict(frozen=True)

    name: str
    description: str
    required_permission: str
    risk_level: RiskLevel = RiskLevel.LOW
    requires_hitl: bool = False
    input_schema: dict[str, Any] = Field(default_factory=dict)


class McpToolCallRequest(BaseModel):
    """Zero-trust MCP Tool invocation request."""

    model_config = ConfigDict(frozen=True)

    tool_name: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    idempotency_key: str | None = None


class McpToolCallResult(BaseModel):
    """Result of an MCP Tool invocation (completed or suspended for HITL)."""

    model_config = ConfigDict(frozen=True)

    tool_name: str
    status: str  # COMPLETED | HITL_PENDING | DENIED | ERROR
    output: dict[str, Any] = Field(default_factory=dict)
    hitl_ticket_id: str | None = None
    reason: str | None = None


class HitlApprovalTicket(BaseModel):
    """Human-in-the-loop suspension ticket for high-risk AI actions."""

    model_config = ConfigDict(frozen=True)

    ticket_id: str
    tenant_id: str
    agent_id: str
    acting_on_behalf_of: str
    tool_name: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    status: str = "PENDING"  # PENDING | APPROVED | REJECTED
    reviewer_id: str | None = None
    review_comment: str | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    resolved_at: datetime | None = None
