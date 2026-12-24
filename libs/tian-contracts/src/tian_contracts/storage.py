"""Dynamic DB vs. Table sharding topology contracts."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class IsolationMode(StrEnum):
    """Runtime storage isolation mode selectable per tenant without code changes."""

    SHARED_TABLE_RLS = "SHARED_TABLE_RLS"
    SHARED_DB_TABLE_SHARD = "SHARED_DB_TABLE_SHARD"
    DEDICATED_DB = "DEDICATED_DB"


class MigrationState(StrEnum):
    """Online tenant storage migration lifecycle state."""

    ACTIVE = "ACTIVE"
    DUAL_WRITE = "DUAL_WRITE"
    VERIFY = "VERIFY"
    CUTOVER = "CUTOVER"


class TenantStoragePolicy(BaseModel):
    """Hot-reloadable per-tenant storage routing policy."""

    model_config = ConfigDict(frozen=True)

    tenant_id: str
    root_tenant_id: str
    isolation_mode: IsolationMode = IsolationMode.SHARED_TABLE_RLS
    shard_key: str = "default"
    database_url: str | None = None
    schema_name: str | None = None
    table_prefix: str | None = None
    migration_state: MigrationState = MigrationState.ACTIVE
    target_shard_key: str | None = None
    target_database_url: str | None = None
    target_schema_name: str | None = None
    version: int = 1
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
