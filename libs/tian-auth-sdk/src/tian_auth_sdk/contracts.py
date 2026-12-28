"""Frozen authorization contracts shared between IAM control plane and business services."""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field


class DataScopeType(StrEnum):
    """8-level EHS row-level data authorization scopes."""

    SELF = "SELF"
    SELF_AND_PARTICIPANT = "SELF_AND_PARTICIPANT"
    DEPT = "DEPT"
    DEPT_SUBTREE = "DEPT_SUBTREE"
    SITE_GRID = "SITE_GRID"
    TENANT = "TENANT"
    TENANT_SUBTREE = "TENANT_SUBTREE"
    CUSTOM = "CUSTOM"


class FieldVisibility(StrEnum):
    """Field-level access visibility ordered from least to most restrictive."""

    READ_WRITE = "READ_WRITE"
    READ_ONLY = "READ_ONLY"
    MASKED = "MASKED"
    HIDDEN = "HIDDEN"


FIELD_VISIBILITY_RANK: dict[FieldVisibility, int] = {
    FieldVisibility.READ_WRITE: 0,
    FieldVisibility.READ_ONLY: 1,
    FieldVisibility.MASKED: 2,
    FieldVisibility.HIDDEN: 3,
}


def most_restrictive_visibility(
    a: FieldVisibility | str,
    b: FieldVisibility | str,
) -> FieldVisibility:
    """Return the more restrictive visibility (HIDDEN > MASKED > READ_ONLY > READ_WRITE)."""
    va = FieldVisibility(a)
    vb = FieldVisibility(b)
    return va if FIELD_VISIBILITY_RANK[va] >= FIELD_VISIBILITY_RANK[vb] else vb


class RiskTier(StrEnum):
    """Execution risk classification for AI Agent MCP tools and high-risk actions."""

    L0_READ = "L0_READ"
    L1_DRAFT = "L1_DRAFT"
    L2_HIGH_RISK = "L2_HIGH_RISK"


class ModuleDataScope(BaseModel):
    """Compiled row-level data scope for a single business module."""

    scope_type: DataScopeType
    allow_subtree_read: bool = False
    allowed_tenant_ids: list[str] = Field(default_factory=list)
    allowed_tenant_path_prefix: str | None = None
    allowed_dept_ids: list[str] = Field(default_factory=list)
    allowed_site_ids: list[str] = Field(default_factory=list)
    include_self: bool = True


class CompiledAuthzSnapshot(BaseModel):
    """Self-contained authorization snapshot compiled by iam-service for local PEP evaluation."""

    user_id: str
    actor_tenant_id: str
    root_tenant_id: str
    effective_tenant_id: str
    effective_tenant_path: str
    db_shard_key: str
    perm_version: int
    feature_flags: list[str] = Field(default_factory=list)
    action_perms: list[str] = Field(default_factory=list)
    # 终端用户在目标租户下生效的角色编码（含代理角色），供 AI 工具/RAG
    # 按角色二次过滤；旧快照无此字段时默认为空（fail-closed）。
    role_codes: list[str] = Field(default_factory=list)
    abac_facts: dict[str, Any] = Field(default_factory=dict)
    data_scopes: dict[str, ModuleDataScope] = Field(default_factory=dict)
    field_policies: dict[str, dict[str, FieldVisibility] | FieldVisibility] = Field(
        default_factory=dict
    )
    dynamic_sod_rules: list[dict[str, Any]] = Field(default_factory=list)
    delegated_from: list[str] = Field(default_factory=list)
    excluded_tenant_ids: list[str] = Field(default_factory=list)
    excluded_dept_ids: list[str] = Field(default_factory=list)
    exclude_conditions: list[dict[str, Any]] = Field(default_factory=list)
    deny_reasons: list[dict[str, Any]] = Field(default_factory=list)

    def has_feature(self, feature_key: str) -> bool:
        """Check whether the target tenant has the requested SaaS feature flag enabled."""
        return feature_key in self.feature_flags

    def get_module_scope(self, module: str) -> ModuleDataScope | None:
        """Return the compiled ModuleDataScope for a module, falling back to default '*' if present."""
        return self.data_scopes.get(module) or self.data_scopes.get("*")

    def get_field_policy(self, module: str | None = None) -> dict[str, FieldVisibility]:
        """Extract a flat field -> FieldVisibility policy map for a given module or global flat entries."""
        resolved: dict[str, FieldVisibility] = {}
        # Global flat policies (field -> FieldVisibility)
        for key, value in self.field_policies.items():
            if isinstance(value, FieldVisibility):
                resolved[key] = value
        # Wildcard module policies
        wildcard = self.field_policies.get("*")
        if isinstance(wildcard, dict):
            for field_name, vis in wildcard.items():
                resolved[field_name] = (
                    most_restrictive_visibility(resolved[field_name], vis)
                    if field_name in resolved
                    else FieldVisibility(vis)
                )
        # Specific module policies
        if module is not None:
            mod_policy = self.field_policies.get(module)
            if isinstance(mod_policy, dict):
                for field_name, vis in mod_policy.items():
                    resolved[field_name] = (
                        most_restrictive_visibility(resolved[field_name], vis)
                        if field_name in resolved
                        else FieldVisibility(vis)
                    )
        return resolved
