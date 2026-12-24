"""Parent-child hierarchical multi-tenant AuthZ & 4D Hybrid Engine (RBAC + ABAC + DataScope + ReBAC + OBO)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable

import httpx
from tian_auth_sdk.context import ActorType, TenantContext
from tian_contracts.workflows import RebacRelationTuple


class AuthzViolationError(PermissionError):
    """Raised when 4D HybridAuthzEngine denies an operation."""

    def __init__(self, reason: str, *, code: str = "AUTHZ_DENIED") -> None:
        super().__init__(reason)
        self.code = code
        self.reason = reason


@runtime_checkable
class RebacProvider(Protocol):
    """Zanzibar / OpenFGA relation provider for dynamic collaboration permissions."""

    async def grant(self, tuple_obj: RebacRelationTuple) -> None: ...

    async def revoke(self, tuple_obj: RebacRelationTuple) -> None: ...

    async def check(self, tenant_id: str, subject: str, relation: str, object_ref: str) -> bool: ...

    async def list_objects(self, tenant_id: str, subject: str, relation: str) -> list[str]: ...


class InMemoryRebacProvider:
    """Zero-Docker in-memory OpenFGA-compatible ReBAC store."""

    def __init__(self) -> None:
        self._tuples: set[tuple[str, str, str, str]] = set()

    async def grant(self, tuple_obj: RebacRelationTuple) -> None:
        self._tuples.add((tuple_obj.tenant_id, tuple_obj.subject, tuple_obj.relation, tuple_obj.object_ref))

    async def revoke(self, tuple_obj: RebacRelationTuple) -> None:
        self._tuples.discard(
            (tuple_obj.tenant_id, tuple_obj.subject, tuple_obj.relation, tuple_obj.object_ref)
        )

    async def check(self, tenant_id: str, subject: str, relation: str, object_ref: str) -> bool:
        if (tenant_id, subject, relation, object_ref) in self._tuples:
            return True
        # Implicit hierarchy: approver/editor implies viewer
        if relation == "viewer":
            return (
                (tenant_id, subject, "approver", object_ref) in self._tuples
                or (tenant_id, subject, "editor", object_ref) in self._tuples
                or (tenant_id, subject, "cc", object_ref) in self._tuples
            )
        return False

    async def list_objects(self, tenant_id: str, subject: str, relation: str) -> list[str]:
        allowed_rels = {relation}
        if relation == "viewer":
            allowed_rels.update({"approver", "editor", "cc"})
        return sorted(
            {
                obj
                for (tid, subj, rel, obj) in self._tuples
                if tid == tenant_id and subj == subject and rel in allowed_rels
            }
        )


class OpenFgaRebacProvider:
    """Production HTTP client for OpenFGA (Zanzibar ReBAC)."""

    def __init__(self, api_url: str, store_id: str, *, timeout: float = 3.0) -> None:
        self.api_url = api_url.rstrip("/")
        self.store_id = store_id
        self._client = httpx.AsyncClient(timeout=timeout)

    def _scoped_obj(self, tenant_id: str, object_ref: str) -> str:
        return f"{object_ref}@{tenant_id}"

    async def grant(self, tuple_obj: RebacRelationTuple) -> None:
        await self._client.post(
            f"{self.api_url}/stores/{self.store_id}/write",
            json={
                "writes": {
                    "tuple_keys": [
                        {
                            "user": tuple_obj.subject,
                            "relation": tuple_obj.relation,
                            "object": self._scoped_obj(tuple_obj.tenant_id, tuple_obj.object_ref),
                        }
                    ]
                }
            },
        )

    async def revoke(self, tuple_obj: RebacRelationTuple) -> None:
        await self._client.post(
            f"{self.api_url}/stores/{self.store_id}/write",
            json={
                "deletes": {
                    "tuple_keys": [
                        {
                            "user": tuple_obj.subject,
                            "relation": tuple_obj.relation,
                            "object": self._scoped_obj(tuple_obj.tenant_id, tuple_obj.object_ref),
                        }
                    ]
                }
            },
        )

    async def check(self, tenant_id: str, subject: str, relation: str, object_ref: str) -> bool:
        resp = await self._client.post(
            f"{self.api_url}/stores/{self.store_id}/check",
            json={
                "tuple_key": {
                    "user": subject,
                    "relation": relation,
                    "object": self._scoped_obj(tenant_id, object_ref),
                }
            },
        )
        resp.raise_for_status()
        return bool(resp.json().get("allowed", False))

    async def list_objects(self, tenant_id: str, subject: str, relation: str) -> list[str]:
        resp = await self._client.post(
            f"{self.api_url}/stores/{self.store_id}/list-objects",
            json={"user": subject, "relation": relation, "type": "document"},
        )
        resp.raise_for_status()
        suffix = f"@{tenant_id}"
        return [o[: -len(suffix)] for o in resp.json().get("objects", []) if o.endswith(suffix)]

    async def close(self) -> None:
        await self._client.aclose()


@dataclass(frozen=True)
class TenantDrilldownPolicy:
    """Computed parent-child tenant access rule for a request."""

    can_read_subtree: bool
    path_prefix: str
    pinned_write_tenant_id: str


def _validate_materialized_path(path: str) -> str:
    """Validate canonical tenant path (e.g. '/grp_a/east/'), blocking traversal & root wildcard."""
    cleaned = (path or "").strip()
    if not cleaned or cleaned == "/" or ".." in cleaned or "//" in cleaned:
        raise AuthzViolationError(f"Malformed tenant path rejected: {path!r}", code="INVALID_TENANT_PATH")
    if not cleaned.startswith("/"):
        raise AuthzViolationError(f"Tenant path must start with '/': {path!r}", code="INVALID_TENANT_PATH")
    segments = [seg for seg in cleaned.split("/") if seg]
    if not segments:
        raise AuthzViolationError(
            f"Tenant path must contain at least one segment: {path!r}", code="INVALID_TENANT_PATH"
        )
    return "/" + "/".join(segments) + "/"


def evaluate_parent_child_tenant_access(
    ctx: TenantContext,
    *,
    target_tenant_id: str,
    target_tenant_path: str,
    target_allow_group_drilldown: bool = True,
    is_write: bool = False,
) -> TenantDrilldownPolicy:
    """Enforce parent-child tenant drilldown for reads and strict write-pinning for writes."""
    actor_path = _validate_materialized_path(ctx.effective_tenant_path)
    target_path = _validate_materialized_path(target_tenant_path)

    if is_write:
        pinned = ctx.effective_write_tenant_id
        if target_tenant_id != pinned:
            raise AuthzViolationError(
                f"Write denied: write_tenant_id is pinned to {pinned!r}, "
                f"cannot write to {target_tenant_id!r}.",
                code="WRITE_TENANT_PIN_VIOLATION",
            )
        return TenantDrilldownPolicy(
            can_read_subtree=False,
            path_prefix=actor_path,
            pinned_write_tenant_id=pinned,
        )

    # Read path: same tenant always allowed
    if target_tenant_id == ctx.effective_tenant_id:
        return TenantDrilldownPolicy(
            can_read_subtree=ctx.allow_subtree_read,
            path_prefix=actor_path,
            pinned_write_tenant_id=ctx.effective_write_tenant_id,
        )

    # Parent -> Child drilldown check via canonical materialized path prefix
    if (
        ctx.allow_subtree_read
        and target_allow_group_drilldown
        and target_path != actor_path
        and target_path.startswith(actor_path)
    ):
        return TenantDrilldownPolicy(
            can_read_subtree=True,
            path_prefix=actor_path,
            pinned_write_tenant_id=ctx.effective_write_tenant_id,
        )

    raise AuthzViolationError(
        f"Cross-tenant read denied: {ctx.effective_tenant_id!r} cannot access {target_tenant_id!r}.",
        code="TENANT_DRILLDOWN_DENIED",
    )


class HybridAuthzEngine:
    """4D Hybrid AuthZ: RBAC + Deny-First + Parent-Child Tenant + ReBAC + SoD + AI OBO."""

    def __init__(self, rebac: RebacProvider | None = None) -> None:
        self.rebac: RebacProvider = rebac or InMemoryRebacProvider()

    async def authorize(
        self,
        ctx: TenantContext,
        *,
        permission: str,
        granted_permissions: set[str],
        denied_permissions: set[str] | None = None,
        object_ref: str | None = None,
        rebac_relation: str = "viewer",
        record_creator_id: str | None = None,
        enforce_dynamic_sod: bool = False,
        tool_name: str | None = None,
    ) -> dict[str, Any]:
        """Evaluate 4D authorization with Deny-First and AI OBO ceiling."""
        denied = denied_permissions or set()

        # 1. Explicit Deny-First always overrides everything (even ReBAC)
        if permission in denied or "*" in denied:
            raise AuthzViolationError(f"Explicitly denied permission {permission!r}", code="EXPLICIT_DENY")

        # 2. AI Agent Zero-Trust OBO & Tool Ceiling enforcement
        if ctx.actor_type == ActorType.AI_AGENT:
            if not ctx.acting_on_behalf_of:
                raise AuthzViolationError(
                    "AI_AGENT must carry acting_on_behalf_of human subject.",
                    code="AI_OBO_REQUIRED",
                )
            if tool_name and ctx.agent_tool_ceiling is not None and tool_name not in ctx.agent_tool_ceiling:
                raise AuthzViolationError(
                    f"AI Agent tool {tool_name!r} exceeds agent_tool_ceiling.",
                    code="AI_TOOL_CEILING_EXCEEDED",
                )

        # 3. Dynamic SoD (initiator cannot approve/audit their own record)
        if enforce_dynamic_sod and record_creator_id:
            effective_human = ctx.acting_on_behalf_of if ctx.actor_type == ActorType.AI_AGENT else ctx.user_id
            if effective_human == record_creator_id:
                raise AuthzViolationError(
                    "Dynamic SoD violation: initiator cannot self-approve their own submission.",
                    code="DYNAMIC_SOD_VIOLATION",
                )

        # 4. RBAC check
        if permission in granted_permissions or "*" in granted_permissions:
            return {"allowed": True, "source": "RBAC"}

        # 5. ReBAC fallback (e.g. ad-hoc workflow add-sign, transfer, CC)
        if object_ref:
            subject = f"user:{ctx.acting_on_behalf_of or ctx.user_id}"
            if await self.rebac.check(ctx.effective_tenant_id, subject, rebac_relation, object_ref):
                return {"allowed": True, "source": "REBAC"}

        raise AuthzViolationError(f"Missing permission {permission!r}", code="PERMISSION_DENIED")
