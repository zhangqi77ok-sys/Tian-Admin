"""Local Policy Enforcement Point (PEP), snapshot cache, AI Agent OBO guard, and FastAPI helpers."""

from __future__ import annotations

import time
from collections.abc import AsyncIterator, Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any, Literal, Protocol, runtime_checkable

from fastapi import HTTPException, Request

from tian_auth_sdk.context import ActorType, TenantContext, tenant_context_scope
from tian_auth_sdk.contracts import CompiledAuthzSnapshot, RiskTier
from tian_auth_sdk.token import (
    TokenConfig,
    TokenError,
    verify_access_token,
    verify_internal_context,
)

INTERNAL_CONTEXT_HEADER = "X-Internal-Context"


class AuthzDeniedError(PermissionError):
    """Raised when local PEP authorization denies an action, SoD check, cert check, or AI tool call."""

    def __init__(self, reason: str, *, code: str = "AUTHZ_DENIED") -> None:
        super().__init__(reason)
        self.code = code
        self.reason = reason
        self.status_code = 403


@runtime_checkable
class SnapshotProvider(Protocol):
    """Protocol implemented by IAM clients or in-process bridges to supply CompiledAuthzSnapshot."""

    async def get_snapshot(
        self,
        user_id: str,
        effective_tenant_id: str,
        *,
        expected_perm_version: int | None = None,
    ) -> CompiledAuthzSnapshot: ...


class InMemorySnapshotCache:
    """Version-aware in-memory cache of CompiledAuthzSnapshot keyed by (user_id, effective_tenant_id)."""

    def __init__(
        self,
        *,
        ttl_seconds: float | None = 300.0,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._ttl_seconds = ttl_seconds
        self._clock = clock or time.monotonic
        self._entries: dict[tuple[str, str], tuple[CompiledAuthzSnapshot, float | None]] = {}

    def get(
        self,
        user_id: str,
        effective_tenant_id: str,
        *,
        min_perm_version: int | None = None,
    ) -> CompiledAuthzSnapshot | None:
        """Retrieve a cached snapshot if present, unexpired, and >= min_perm_version."""
        key = (user_id, effective_tenant_id)
        item = self._entries.get(key)
        if item is None:
            return None

        snapshot, expires_at = item
        if expires_at is not None and self._clock() > expires_at:
            self._entries.pop(key, None)
            return None

        if min_perm_version is not None and snapshot.perm_version < min_perm_version:
            self._entries.pop(key, None)
            return None

        return snapshot

    def set(self, snapshot: CompiledAuthzSnapshot) -> None:
        """Store or overwrite a snapshot in cache."""
        expires_at = self._clock() + self._ttl_seconds if self._ttl_seconds is not None else None
        self._entries[(snapshot.user_id, snapshot.effective_tenant_id)] = (snapshot, expires_at)

    # Convenience alias
    put = set

    def invalidate_user(self, user_id: str) -> int:
        """Evict all cached snapshots for a given user across all tenants."""
        keys = [k for k in self._entries if k[0] == user_id]
        for key in keys:
            self._entries.pop(key, None)
        return len(keys)

    def invalidate_tenant(self, tenant_id: str) -> int:
        """Evict all cached snapshots associated with a tenant (effective, actor, or root)."""
        keys = [
            k
            for k, (snap, _) in self._entries.items()
            if k[1] == tenant_id
            or snap.effective_tenant_id == tenant_id
            or snap.actor_tenant_id == tenant_id
            or snap.root_tenant_id == tenant_id
        ]
        for key in keys:
            self._entries.pop(key, None)
        return len(keys)

    def clear(self) -> None:
        """Clear all entries from the snapshot cache."""
        self._entries.clear()


class CachedSnapshotProvider:
    """Wraps any SnapshotProvider with an InMemorySnapshotCache honoring perm_version freshness."""

    def __init__(
        self,
        upstream: SnapshotProvider,
        cache: InMemorySnapshotCache | None = None,
    ) -> None:
        self.upstream = upstream
        self.cache = cache or InMemorySnapshotCache()

    async def get_snapshot(
        self,
        user_id: str,
        effective_tenant_id: str,
        *,
        expected_perm_version: int | None = None,
    ) -> CompiledAuthzSnapshot:
        cached = self.cache.get(
            user_id,
            effective_tenant_id,
            min_perm_version=expected_perm_version,
        )
        if cached is not None:
            return cached

        snapshot = await self.upstream.get_snapshot(
            user_id,
            effective_tenant_id,
            expected_perm_version=expected_perm_version,
        )
        self.cache.set(snapshot)
        return snapshot


def _perm_matches(granted: list[str], required: str) -> bool:
    for pattern in granted:
        if pattern in ("*", required):
            return True
        if pattern.endswith(":*") and required.startswith(pattern[:-1]):
            return True
    return False


def _action_matches(rule_action: str, actual_action: str) -> bool:
    if rule_action == actual_action:
        return True
    if ":" not in rule_action or ":" not in actual_action:
        return rule_action.rsplit(":", 1)[-1] == actual_action.rsplit(":", 1)[-1]
    return False


def _parse_expiry(raw: Any) -> datetime | None:
    if isinstance(raw, datetime):
        return raw if raw.tzinfo is not None else raw.replace(tzinfo=UTC)
    if isinstance(raw, date):
        return datetime(raw.year, raw.month, raw.day, 23, 59, 59, tzinfo=UTC)
    if isinstance(raw, str):
        text_val = raw.strip()
        if text_val.endswith("Z"):
            text_val = text_val[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(text_val)
            return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)
        except ValueError:
            return None
    return None


def _is_cert_valid(abac_facts: Mapping[str, Any], cert_key: str, now: datetime) -> tuple[bool, str]:
    certs_container = abac_facts.get("certs")
    cert_val: Any = None
    if isinstance(certs_container, Mapping) and cert_key in certs_container:
        cert_val = certs_container[cert_key]
    elif cert_key in abac_facts:
        cert_val = abac_facts[cert_key]

    if cert_val is None or cert_val is False:
        return False, f"Required safety qualification certificate '{cert_key}' is missing."

    if cert_val is True:
        return True, ""

    if isinstance(cert_val, Mapping):
        if cert_val.get("valid") is False or cert_val.get("status") in ("EXPIRED", "REVOKED"):
            return False, f"Safety certificate '{cert_key}' is not valid."
        expiry_raw = cert_val.get("valid_until") or cert_val.get("expires_at")
        if expiry_raw is not None:
            expiry = _parse_expiry(expiry_raw)
            if expiry is None or now > expiry:
                return False, f"Safety certificate '{cert_key}' has expired."
        return True, ""

    expiry = _parse_expiry(cert_val)
    if expiry is not None:
        if now > expiry:
            return False, f"Safety certificate '{cert_key}' has expired."
        return True, ""

    return bool(cert_val), ""


class PEPGuard:
    """Stateless local Policy Enforcement Point evaluating CompiledAuthzSnapshot + TenantContext."""

    def _validate_binding(self, snapshot: CompiledAuthzSnapshot, ctx: TenantContext) -> None:
        if snapshot.user_id != ctx.user_id:
            raise AuthzDeniedError(
                "Snapshot user_id does not match TenantContext user_id.",
                code="CONTEXT_MISMATCH",
            )
        if snapshot.root_tenant_id != ctx.root_tenant_id:
            raise AuthzDeniedError(
                "Snapshot root_tenant_id does not match TenantContext root_tenant_id.",
                code="CROSS_GROUP_DENIED",
            )
        if snapshot.effective_tenant_id != ctx.effective_tenant_id:
            raise AuthzDeniedError(
                "Snapshot effective_tenant_id does not match TenantContext effective_tenant_id.",
                code="TENANT_MISMATCH",
            )
        if snapshot.perm_version < ctx.perm_version:
            raise AuthzDeniedError(
                f"Stale authorization snapshot "
                f"(snapshot v{snapshot.perm_version} < context v{ctx.perm_version}).",
                code="STALE_SNAPSHOT",
            )

    def check_permission(
        self,
        snapshot: CompiledAuthzSnapshot,
        perm_code: str,
        ctx: TenantContext,
        *,
        required_feature: str | None = None,
        required_cert_key: str | None = None,
        now: datetime | None = None,
    ) -> bool:
        """Verify context binding, SaaS feature flag, RBAC permission, AI ceiling, and optional ABAC cert.

        Returns True on allow; raises `AuthzDeniedError` on any violation.
        """
        self._validate_binding(snapshot, ctx)

        if required_feature is not None and not snapshot.has_feature(required_feature):
            raise AuthzDeniedError(
                f"Tenant lacks required SaaS feature flag '{required_feature}'.",
                code="FEATURE_DISABLED",
            )

        if not _perm_matches(snapshot.action_perms, perm_code):
            raise AuthzDeniedError(
                f"User '{ctx.user_id}' lacks required permission '{perm_code}'.",
                code="PERMISSION_DENIED",
            )

        if ctx.actor_type == ActorType.AI_AGENT:
            if ctx.agent_tool_ceiling is None or not _perm_matches(ctx.agent_tool_ceiling, perm_code):
                raise AuthzDeniedError(
                    f"Permission '{perm_code}' exceeds AI Agent tool ceiling.",
                    code="AGENT_CEILING_EXCEEDED",
                )

        if required_cert_key is not None:
            current_time = now or datetime.now(UTC)
            ok, reason = _is_cert_valid(snapshot.abac_facts, required_cert_key, current_time)
            if not ok:
                raise AuthzDeniedError(reason, code="CERT_INVALID_OR_EXPIRED")

        return True

    def check_dynamic_sod(
        self,
        snapshot: CompiledAuthzSnapshot,
        existing_action_actors: Mapping[str, str | None],
        next_action: str,
        actor_id: str,
    ) -> bool:
        """Enforce runtime Dynamic Separation of Duties (SoD) against prior action actors on a record.

        Returns True when no conflicting rule is violated; raises `AuthzDeniedError` on conflict.
        """
        for rule in snapshot.dynamic_sod_rules:
            mode = str(rule.get("enforcement_mode", "BLOCK")).upper()
            if mode == "WARN":
                continue

            items = rule.get("conflict_items") or rule.get("actions") or []
            if not isinstance(items, list) or len(items) < 2:
                continue

            matched_next = [item for item in items if _action_matches(str(item), next_action)]
            if not matched_next:
                continue

            for other_rule_action in items:
                if _action_matches(str(other_rule_action), next_action):
                    continue
                for recorded_action, recorded_actor in existing_action_actors.items():
                    if (
                        recorded_actor
                        and recorded_actor == actor_id
                        and _action_matches(str(other_rule_action), recorded_action)
                    ):
                        rule_code = rule.get("code", "DYNAMIC_SOD")
                        raise AuthzDeniedError(
                            f"Dynamic SoD violation ({rule_code}): actor '{actor_id}' performed "
                            f"'{recorded_action}' and cannot also perform '{next_action}'.",
                            code="DYNAMIC_SOD_VIOLATION",
                        )

        return True

    def check_agent_tool_call(
        self,
        snapshot: CompiledAuthzSnapshot,
        ctx: TenantContext,
        tool_code: str,
        risk_tier: RiskTier,
    ) -> Literal["ALLOW", "REQUIRE_CONFIRM", "REQUIRE_HITL"]:
        """Evaluate an AI Agent MCP tool invocation using OBO intersection (`UserPerm ∩ AgentCeiling`).

        Raises `AuthzDeniedError` if the user lacks `tool_code` or the tool exceeds `agent_tool_ceiling`.
        Returns the execution gate decision corresponding to `risk_tier`.
        """
        self._validate_binding(snapshot, ctx)

        if not _perm_matches(snapshot.action_perms, tool_code):
            raise AuthzDeniedError(
                f"OBO user '{ctx.user_id}' lacks permission for MCP tool '{tool_code}'.",
                code="OBO_USER_PERMISSION_DENIED",
            )

        if ctx.actor_type == ActorType.AI_AGENT:
            if ctx.agent_tool_ceiling is None or not _perm_matches(ctx.agent_tool_ceiling, tool_code):
                raise AuthzDeniedError(
                    f"MCP tool '{tool_code}' is not permitted within agent_tool_ceiling.",
                    code="AGENT_CEILING_EXCEEDED",
                )

        tier = RiskTier(risk_tier)
        if tier == RiskTier.L0_READ:
            return "ALLOW"
        if tier == RiskTier.L1_DRAFT:
            return "REQUIRE_CONFIRM"
        return "REQUIRE_HITL"


@dataclass
class AuthzContext:
    """Request-scoped authorization bundle injected into FastAPI endpoints."""

    ctx: TenantContext
    snapshot: CompiledAuthzSnapshot
    guard: PEPGuard

    def require_permission(
        self,
        perm_code: str,
        *,
        required_feature: str | None = None,
        required_cert_key: str | None = None,
    ) -> bool:
        """Delegate permission verification to the bundled PEPGuard."""
        return self.guard.check_permission(
            self.snapshot,
            perm_code,
            self.ctx,
            required_feature=required_feature,
            required_cert_key=required_cert_key,
        )

    def require_dynamic_sod(
        self,
        existing_action_actors: Mapping[str, str | None],
        next_action: str,
        actor_id: str | None = None,
    ) -> bool:
        """Delegate dynamic SoD verification to the bundled PEPGuard."""
        return self.guard.check_dynamic_sod(
            self.snapshot,
            existing_action_actors,
            next_action,
            actor_id or self.ctx.user_id,
        )

    def evaluate_agent_tool(
        self,
        tool_code: str,
        risk_tier: RiskTier,
    ) -> Literal["ALLOW", "REQUIRE_CONFIRM", "REQUIRE_HITL"]:
        """Delegate AI Agent OBO tool evaluation to the bundled PEPGuard."""
        return self.guard.check_agent_tool_call(self.snapshot, self.ctx, tool_code, risk_tier)


def extract_context_from_request(
    request: Request,
    *,
    internal_secret: str | None = None,
    token_config: TokenConfig | None = None,
    header_name: str = INTERNAL_CONTEXT_HEADER,
) -> TenantContext:
    """Extract and cryptographically verify TenantContext from an incoming FastAPI Request.

    Supports HMAC-signed internal context headers (`X-Internal-Context`) and Bearer JWTs.
    Raises HTTP 401 on missing, expired, or tampered credentials.
    """
    signed_header = request.headers.get(header_name)
    if signed_header is not None:
        if not internal_secret:
            raise HTTPException(
                status_code=401,
                detail="Internal context verification secret is not configured.",
            )
        try:
            return verify_internal_context(signed_header, internal_secret)
        except TokenError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc

    auth_header = request.headers.get("Authorization")
    if auth_header and auth_header.lower().startswith("bearer "):
        if token_config is None:
            raise HTTPException(
                status_code=401,
                detail="Bearer JWT authentication is not configured for this service.",
            )
        token = auth_header[7:].strip()
        try:
            claims = verify_access_token(token, token_config)
            return TenantContext.model_validate(claims)
        except Exception as exc:
            raise HTTPException(status_code=401, detail=f"Invalid bearer token: {exc}") from exc

    raise HTTPException(
        status_code=401,
        detail=f"Missing authentication context ({header_name} or Bearer token).",
    )


def build_authz_dependency(
    snapshot_provider: SnapshotProvider,
    *,
    internal_secret: str | None = None,
    token_config: TokenConfig | None = None,
    cache: InMemorySnapshotCache | None = None,
    guard: PEPGuard | None = None,
    header_name: str = INTERNAL_CONTEXT_HEADER,
) -> Callable[[Request], AsyncIterator[AuthzContext]]:
    """Build a FastAPI yield-dependency that verifies context, binds ContextVar, and loads snapshot."""
    effective_provider: SnapshotProvider = (
        CachedSnapshotProvider(snapshot_provider, cache) if cache is not None else snapshot_provider
    )
    effective_guard = guard or PEPGuard()

    async def _dependency(request: Request) -> AsyncIterator[AuthzContext]:
        ctx = extract_context_from_request(
            request,
            internal_secret=internal_secret,
            token_config=token_config,
            header_name=header_name,
        )
        try:
            snapshot = await effective_provider.get_snapshot(
                ctx.user_id,
                ctx.effective_tenant_id,
                expected_perm_version=ctx.perm_version,
            )
        except AuthzDeniedError as exc:
            raise HTTPException(status_code=403, detail=exc.reason) from exc

        with tenant_context_scope(ctx):
            yield AuthzContext(ctx=ctx, snapshot=snapshot, guard=effective_guard)

    return _dependency
