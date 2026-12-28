"""Unit & security tests for tian_auth_sdk: ContextVar, sharding, RLS, crypto, PEP, field policies."""

from __future__ import annotations

import asyncio
import base64
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import String, select, text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.pool import StaticPool
from tian_auth_sdk.context import (
    ActorType,
    SecurityContextMissingError,
    TenantContext,
    get_tenant_context,
    require_tenant_context,
    tenant_context_scope,
)
from tian_auth_sdk.contracts import (
    CompiledAuthzSnapshot,
    DataScopeType,
    FieldVisibility,
    ModuleDataScope,
    RiskTier,
)
from tian_auth_sdk.events import DomainEvent, InMemoryEventBus
from tian_auth_sdk.pep import (
    AuthzDeniedError,
    CachedSnapshotProvider,
    InMemorySnapshotCache,
    PEPGuard,
)
from tian_auth_sdk.rls import attach_pg_rls_listener, system_bypass_scope
from tian_auth_sdk.scope_compiler import (
    apply_field_policy,
    compile_data_scope_filters,
    filter_writable_fields,
)
from tian_auth_sdk.sharding import (
    AsyncShardRouter,
    MissingShardKeyError,
    UnknownShardError,
    extract_shard_gene,
    generate_uuid7,
    shard_gene_from_key,
)
from tian_auth_sdk.token import (
    ContextSignatureError,
    TokenConfig,
    TokenError,
    TokenExpiredError,
    blind_index_hmac,
    create_access_token,
    decrypt_field,
    encrypt_field,
    sign_internal_context,
    verify_access_token,
    verify_internal_context,
)


class _ShardTestBase(DeclarativeBase):
    pass


class _ShardItem(_ShardTestBase):
    __tablename__ = "shard_items"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    root_tenant_id: Mapped[str] = mapped_column(String(64), nullable=False)
    tenant_id: Mapped[str] = mapped_column(String(64), nullable=False)
    tenant_path: Mapped[str] = mapped_column(String(255), nullable=False)
    dept_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    site_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    reporter_id: Mapped[str] = mapped_column(String(64), nullable=False)
    label: Mapped[str] = mapped_column(String(128), nullable=False)


def _make_ctx(
    *,
    user_id: str = "u-1",
    actor_tenant_id: str = "t-a",
    effective_tenant_id: str = "t-a",
    root_tenant_id: str = "t-a",
    effective_tenant_path: str = "t-a",
    db_shard_key: str = "shard_01",
    perm_version: int = 1,
    trace_id: str = "trace-1",
    actor_type: ActorType = ActorType.HUMAN,
    allow_subtree_read: bool = False,
    agent_tool_ceiling: list[str] | None = None,
) -> TenantContext:
    return TenantContext(
        user_id=user_id,
        actor_tenant_id=actor_tenant_id,
        effective_tenant_id=effective_tenant_id,
        root_tenant_id=root_tenant_id,
        effective_tenant_path=effective_tenant_path,
        db_shard_key=db_shard_key,
        perm_version=perm_version,
        trace_id=trace_id,
        actor_type=actor_type,
        allow_subtree_read=allow_subtree_read,
        agent_tool_ceiling=agent_tool_ceiling,
    )


async def test_tenant_context_isolation_across_concurrent_asyncio_tasks() -> None:
    """Concurrent asyncio.gather tasks must never leak ContextVar TenantContext across tasks."""
    assert get_tenant_context() is None
    with pytest.raises(SecurityContextMissingError):
        require_tenant_context()

    async def worker(idx: int) -> tuple[int, str, str]:
        ctx = _make_ctx(
            user_id=f"user-{idx}",
            actor_tenant_id=f"tenant-{idx}",
            effective_tenant_id=f"tenant-{idx}",
            root_tenant_id=f"root-{idx}",
            effective_tenant_path=f"root-{idx}.tenant-{idx}",
            db_shard_key="shard_01" if idx % 2 == 0 else "shard_02",
            trace_id=f"trace-{idx}",
        )
        with tenant_context_scope(ctx):
            # Yield across event loop multiple times to provoke task interleaving
            for _ in range(5):
                await asyncio.sleep(0.002)
                active = require_tenant_context()
                assert active.user_id == f"user-{idx}"
                assert active.effective_tenant_id == f"tenant-{idx}"
                assert active.root_tenant_id == f"root-{idx}"
            return idx, require_tenant_context().user_id, require_tenant_context().db_shard_key

    results = await asyncio.gather(*(worker(i) for i in range(25)))
    assert len(results) == 25
    for idx, uid, shard in results:
        assert uid == f"user-{idx}"
        assert shard == ("shard_01" if idx % 2 == 0 else "shard_02")

    # Context must be completely cleaned up after scopes exit
    assert get_tenant_context() is None


async def test_nested_tenant_context_scope_restores_outer_context() -> None:
    outer = _make_ctx(user_id="outer", effective_tenant_id="t-outer", db_shard_key="shard_01")
    inner = _make_ctx(user_id="inner", effective_tenant_id="t-inner", db_shard_key="shard_02")

    with tenant_context_scope(outer):
        assert require_tenant_context().user_id == "outer"
        with tenant_context_scope(inner):
            assert require_tenant_context().user_id == "inner"
            assert require_tenant_context().db_shard_key == "shard_02"
        assert require_tenant_context().user_id == "outer"
        assert require_tenant_context().db_shard_key == "shard_01"

    assert get_tenant_context() is None


async def test_shard_router_isolates_multiple_shards_and_refuses_missing_key() -> None:
    """AsyncShardRouter routes data to distinct DBs and refuses missing/unknown shard keys."""
    router = AsyncShardRouter(sticky_ttl_seconds=10.0)
    router.register_shard("shard_01", "sqlite+aiosqlite:///:memory:")
    router.register_shard("shard_02", "sqlite+aiosqlite:///:memory:")
    router.register_shard("dedicated_db_corp", "sqlite+aiosqlite:///:memory:")

    try:
        # Initialize schema on all shards under system bypass
        with system_bypass_scope():
            for engine in router.get_all_primary_engines().values():
                async with engine.begin() as conn:
                    await conn.run_sync(_ShardTestBase.metadata.create_all)

        # Missing shard_key AND no TenantContext must raise MissingShardKeyError
        with pytest.raises(MissingShardKeyError):
            async with router.get_session():
                pass

        # Unknown shard key must raise UnknownShardError
        with pytest.raises(UnknownShardError):
            async with router.get_session("nonexistent_shard"):
                pass

        # Write one row into each shard via active TenantContext
        shard_specs = [
            ("shard_01", "grp-alpha", "Alpha Row"),
            ("shard_02", "grp-beta", "Beta Row"),
            ("dedicated_db_corp", "grp-mega", "MegaCorp Dedicated Row"),
        ]
        for shard_key, root_id, label in shard_specs:
            ctx = _make_ctx(
                user_id=f"u-{root_id}",
                actor_tenant_id=root_id,
                effective_tenant_id=root_id,
                root_tenant_id=root_id,
                effective_tenant_path=root_id,
                db_shard_key=shard_key,
            )
            with tenant_context_scope(ctx):
                async with router.get_session() as session:
                    session.add(
                        _ShardItem(
                            id=generate_uuid7(shard_gene_from_key(shard_key)),
                            root_tenant_id=root_id,
                            tenant_id=root_id,
                            tenant_path=root_id,
                            reporter_id=ctx.user_id,
                            label=label,
                        )
                    )
                    await session.commit()

        # Verify each shard ONLY contains its own rows (physical DB separation)
        for shard_key, root_id, expected_label in shard_specs:
            ctx = _make_ctx(
                user_id=f"u-{root_id}",
                actor_tenant_id=root_id,
                effective_tenant_id=root_id,
                root_tenant_id=root_id,
                effective_tenant_path=root_id,
                db_shard_key=shard_key,
            )
            with tenant_context_scope(ctx):
                async with router.get_session(read_only=True) as session:
                    rows = (await session.execute(select(_ShardItem))).scalars().all()
                    assert len(rows) == 1
                    assert rows[0].label == expected_label
                    assert rows[0].root_tenant_id == root_id
                    assert extract_shard_gene(rows[0].id) == shard_gene_from_key(shard_key)
    finally:
        await router.dispose_all()


async def test_shard_router_read_your_own_writes_sticky_routing() -> None:
    """Reads use replica normally, route to primary while sticky window is active, and revert on expiry."""
    now = [100.0]
    router = AsyncShardRouter(sticky_ttl_seconds=5.0, clock=lambda: now[0])
    router.register_shard(
        "shard_01",
        "sqlite+aiosqlite:///:memory:",
        replica_url="sqlite+aiosqlite:///:memory:",
    )

    try:
        ctx = _make_ctx(user_id="u-writer", effective_tenant_id="t-1", db_shard_key="shard_01")
        with tenant_context_scope(ctx):
            # Before any write, read_only goes to replica
            engine_before, is_primary_before = router.resolve_engine(read_only=True)
            assert is_primary_before is False

            # Write marks sticky window
            router.mark_write_sticky(ctx.effective_tenant_id, ctx.user_id)
            assert router.is_write_sticky(ctx.effective_tenant_id, ctx.user_id) is True

            # Within TTL, read_only must stick to primary
            now[0] = 103.0
            engine_sticky, is_primary_sticky = router.resolve_engine(read_only=True)
            assert is_primary_sticky is True
            assert engine_sticky is not engine_before

            # Different user is NOT sticky and still uses replica
            other_ctx = _make_ctx(user_id="u-other", effective_tenant_id="t-1", db_shard_key="shard_01")
            with tenant_context_scope(other_ctx):
                _, other_is_primary = router.resolve_engine(read_only=True)
                assert other_is_primary is False

            # After TTL expires, writer reverts to replica
            now[0] = 106.0
            assert router.is_write_sticky(ctx.effective_tenant_id, ctx.user_id) is False
            engine_after, is_primary_after = router.resolve_engine(read_only=True)
            assert is_primary_after is False
            assert engine_after is engine_before
    finally:
        await router.dispose_all()


async def test_rls_listener_enforces_tenant_context_and_supports_system_bypass(monkeypatch) -> None:
    """鉴权开启时监听器拒绝无 TenantContext 的事务，ctx/bypass 作用域放行。

    显式 SERVICE_AUTH_REQUIRED=false 的本地开发模式放行无 ctx，
    与中间件 opt-out 口径一致（见 test_p0_rls_enforcement）。
    """
    monkeypatch.setenv("SERVICE_AUTH_REQUIRED", "true")
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    attach_pg_rls_listener(engine.sync_engine)
    # Attaching twice should be idempotent
    attach_pg_rls_listener(engine.sync_engine)

    try:
        # Without TenantContext, beginning a transaction must raise SecurityContextMissingError
        with pytest.raises(SecurityContextMissingError):
            async with engine.begin() as conn:
                await conn.execute(text("SELECT 1"))

        # With system_bypass_scope(), DDL/bootstrap succeeds
        with system_bypass_scope():
            async with engine.begin() as conn:
                res = await conn.execute(text("SELECT 42"))
                assert res.scalar_one() == 42

        # With active TenantContext, normal queries succeed
        ctx = _make_ctx()
        with tenant_context_scope(ctx):
            async with engine.begin() as conn:
                res = await conn.execute(text("SELECT 99"))
                assert res.scalar_one() == 99
    finally:
        await engine.dispose()


def test_internal_context_signing_and_tamper_detection() -> None:
    """HMAC-signed X-Internal-Context roundtrips cleanly and rejects any tampering or wrong secret."""
    secret = "super-secret-internal-key-2026"
    ctx = _make_ctx(
        user_id="u-42",
        actor_tenant_id="t-grp",
        effective_tenant_id="t-plant-1",
        root_tenant_id="t-grp",
        effective_tenant_path="t-grp.t-sub.t-plant-1",
        db_shard_key="shard_01",
        perm_version=7,
        actor_type=ActorType.AI_AGENT,
        allow_subtree_read=True,
        agent_tool_ceiling=["ehs:hazard:read"],
    )

    signed = sign_internal_context(ctx, secret)
    verified = verify_internal_context(signed, secret)
    assert verified == ctx

    # Wrong secret must fail
    with pytest.raises(ContextSignatureError):
        verify_internal_context(signed, "wrong-secret")

    # Tampered payload (e.g., attacker flips effective_tenant_id) must fail
    payload_b64, sig_b64 = signed.split(".")
    tampered_ctx = ctx.model_copy(update={"effective_tenant_id": "t-victim", "root_tenant_id": "t-victim"})
    tampered_b64 = base64.urlsafe_b64encode(tampered_ctx.model_dump_json().encode()).rstrip(b"=").decode()
    with pytest.raises(ContextSignatureError):
        verify_internal_context(f"{tampered_b64}.{sig_b64}", secret)

    # Tampered signature must fail
    bad_sig = sig_b64[:-2] + ("AA" if not sig_b64.endswith("AA") else "BB")
    with pytest.raises(ContextSignatureError):
        verify_internal_context(f"{payload_b64}.{bad_sig}", secret)

    # Malformed header must fail
    with pytest.raises(ContextSignatureError):
        verify_internal_context("not-a-valid-header", secret)


def test_jwt_and_field_crypto_helpers() -> None:
    """JWT access tokens, AES-GCM field encryption, and blind index HMAC work securely."""
    cfg = TokenConfig(secret_key="jwt-secret-key-for-testing-32bytes!", access_token_ttl_seconds=60)
    ctx = _make_ctx(user_id="u-jwt", effective_tenant_id="t-jwt")

    token = create_access_token(ctx, cfg)
    claims = verify_access_token(token, cfg)
    assert claims["sub"] == "u-jwt"
    assert claims["effective_tenant_id"] == "t-jwt"

    # Expired token must raise TokenExpiredError
    expired = create_access_token(ctx, cfg, ttl_seconds=-5)
    with pytest.raises(TokenExpiredError):
        verify_access_token(expired, cfg)

    # AES-GCM encrypt/decrypt roundtrip + tamper detection
    key = "pii-master-key"
    ct1 = encrypt_field("alice@example.com", key)
    ct2 = encrypt_field("alice@example.com", key)
    assert ct1 != ct2  # random 96-bit nonce
    assert decrypt_field(ct1, key) == "alice@example.com"
    with pytest.raises(TokenError):
        decrypt_field(ct1, "wrong-key")

    # Blind index normalizes case/whitespace deterministically
    idx1 = blind_index_hmac("  Alice@Example.COM ", "hmac-key")
    idx2 = blind_index_hmac("alice@example.com", "hmac-key")
    assert idx1 == idx2
    assert idx1 != blind_index_hmac("bob@example.com", "hmac-key")


def test_apply_field_policy_and_filter_writable_fields() -> None:
    """Field policies strip HIDDEN, mask MASKED, keep READ_ONLY on read, and drop non-READ_WRITE writes."""
    role_policy = {
        "reporter_real_name": FieldVisibility.HIDDEN,
        "estimated_cost": FieldVisibility.MASKED,
        "risk_level": FieldVisibility.READ_ONLY,
        "title": FieldVisibility.READ_WRITE,
        "form_data.witness_phone": FieldVisibility.MASKED,
        "form_data.internal_note": FieldVisibility.HIDDEN,
    }
    workflow_node_policy = {
        "title": FieldVisibility.READ_ONLY,  # workflow locks title on CLOSED/RECTIFIED node
        "estimated_cost": FieldVisibility.READ_WRITE,  # less restrictive than MASKED -> MASKED must win!
    }

    payload: dict[str, Any] = {
        "id": "h-1",
        "title": "Chemical Spill",
        "reporter_real_name": "Zhang San",
        "estimated_cost": 125000,
        "risk_level": 4,
        "form_data": {
            "witness_phone": "13800138000",
            "internal_note": "Confidential HR note",
            "location": "Workshop B",
        },
    }

    projected = apply_field_policy(payload, role_policy, workflow_node_policy)
    assert "reporter_real_name" not in projected
    assert projected["estimated_cost"] == "***"
    assert projected["risk_level"] == 4
    assert projected["title"] == "Chemical Spill"
    assert projected["form_data"]["witness_phone"] == "***"
    assert "internal_note" not in projected["form_data"]
    assert projected["form_data"]["location"] == "Workshop B"

    # PATCH write protection: only READ_WRITE fields survive
    patch = {
        "title": "Tampered Title",  # locked by workflow_node_policy -> READ_ONLY
        "risk_level": 1,  # READ_ONLY
        "estimated_cost": 0,  # MASKED
        "reporter_real_name": "Fake Reporter",  # HIDDEN
        "description": "Updated description",  # unspecified -> writable
        "form_data": {
            "witness_phone": "000",  # MASKED -> stripped
            "internal_note": "injected",  # HIDDEN -> stripped
            "location": "Workshop C",  # writable
        },
    }
    filtered = filter_writable_fields(patch, role_policy, workflow_node_policy)
    assert filtered == {
        "description": "Updated description",
        "form_data": {"location": "Workshop C"},
    }


async def test_pep_guard_snapshot_cache_and_event_bus() -> None:
    """PEPGuard enforces RBAC, feature flags, ABAC cert expiry, Dynamic SoD, AI OBO ceiling, and cache."""
    guard = PEPGuard()
    future = (datetime.now(UTC) + timedelta(days=30)).isoformat()
    past = (datetime.now(UTC) - timedelta(days=1)).isoformat()

    ctx = _make_ctx(
        user_id="u-officer",
        actor_tenant_id="t-p1",
        effective_tenant_id="t-p1",
        root_tenant_id="t-grp",
        effective_tenant_path="t-grp.t-p1",
        perm_version=2,
    )
    snap = CompiledAuthzSnapshot(
        user_id="u-officer",
        actor_tenant_id="t-p1",
        root_tenant_id="t-grp",
        effective_tenant_id="t-p1",
        effective_tenant_path="t-grp.t-p1",
        db_shard_key="shard_01",
        perm_version=2,
        feature_flags=["hazard"],
        action_perms=["ehs:hazard:read", "ehs:hazard:close", "mcp:hazard:query", "mcp:hazard:close_major"],
        abac_facts={
            "certs": {
                "safety_officer_cert": {"valid_until": future},
                "expired_cert": {"valid_until": past},
            }
        },
        data_scopes={"hazard": ModuleDataScope(scope_type=DataScopeType.TENANT)},
        dynamic_sod_rules=[
            {
                "code": "SOD_RECTIFY_CLOSE",
                "conflict_items": ["ehs:hazard:rectify", "ehs:hazard:close"],
                "enforcement_mode": "BLOCK",
            }
        ],
    )

    assert guard.check_permission(
        snap, "ehs:hazard:close", ctx, required_feature="hazard", required_cert_key="safety_officer_cert"
    )

    # Expired cert denied
    with pytest.raises(AuthzDeniedError) as exc_cert:
        guard.check_permission(snap, "ehs:hazard:close", ctx, required_cert_key="expired_cert")
    assert exc_cert.value.code == "CERT_INVALID_OR_EXPIRED"

    # Missing SaaS feature denied
    with pytest.raises(AuthzDeniedError) as exc_feat:
        guard.check_permission(snap, "ehs:hazard:read", ctx, required_feature="esg_carbon")
    assert exc_feat.value.code == "FEATURE_DISABLED"

    # Dynamic SoD blocks same actor rectifying and closing
    with pytest.raises(AuthzDeniedError) as exc_sod:
        guard.check_dynamic_sod(snap, {"ehs:hazard:rectify": "u-officer"}, "ehs:hazard:close", "u-officer")
    assert exc_sod.value.code == "DYNAMIC_SOD_VIOLATION"
    assert guard.check_dynamic_sod(snap, {"ehs:hazard:rectify": "u-other"}, "ehs:hazard:close", "u-officer")

    # AI Agent OBO checks ceiling and RiskTier
    agent_ctx = ctx.model_copy(
        update={
            "actor_type": ActorType.AI_AGENT,
            "acting_on_behalf_of": "u-officer",
            "agent_tool_ceiling": ["mcp:hazard:query", "mcp:hazard:close_major"],
        }
    )
    assert guard.check_agent_tool_call(snap, agent_ctx, "mcp:hazard:query", RiskTier.L0_READ) == "ALLOW"
    assert (
        guard.check_agent_tool_call(snap, agent_ctx, "mcp:hazard:close_major", RiskTier.L2_HIGH_RISK)
        == "REQUIRE_HITL"
    )
    with pytest.raises(AuthzDeniedError) as exc_ceil:
        guard.check_agent_tool_call(snap, agent_ctx, "ehs:hazard:close", RiskTier.L1_DRAFT)
    assert exc_ceil.value.code == "AGENT_CEILING_EXCEEDED"

    # Snapshot cache version check + invalidation
    calls = 0

    class _StubProvider:
        async def get_snapshot(
            self,
            user_id: str,
            effective_tenant_id: str,
            *,
            expected_perm_version: int | None = None,
        ) -> CompiledAuthzSnapshot:
            nonlocal calls
            calls += 1
            return snap.model_copy(
                update={"perm_version": max(snap.perm_version, expected_perm_version or 0)}
            )

    cache = InMemorySnapshotCache()
    cached_provider = CachedSnapshotProvider(_StubProvider(), cache)
    s1 = await cached_provider.get_snapshot("u-officer", "t-p1", expected_perm_version=2)
    s2 = await cached_provider.get_snapshot("u-officer", "t-p1", expected_perm_version=2)
    assert s1.perm_version == 2 and s2.perm_version == 2 and calls == 1

    # Bumping expected_perm_version triggers cache miss & reload
    s3 = await cached_provider.get_snapshot("u-officer", "t-p1", expected_perm_version=3)
    assert s3.perm_version == 3 and calls == 2

    assert cache.invalidate_user("u-officer") == 1
    assert cache.get("u-officer", "t-p1") is None

    # Data scope compiler produces filters including root_tenant_id
    filters = compile_data_scope_filters(
        _ShardItem,
        ModuleDataScope(scope_type=DataScopeType.SITE_GRID, allowed_site_ids=["site-1"], include_self=False),
        ctx,
    )
    assert len(filters) == 3

    # InMemoryEventBus dispatches async subscribers
    bus = InMemoryEventBus()
    received: list[DomainEvent] = []

    async def _on_event(ev: DomainEvent) -> None:
        received.append(ev)

    bus.subscribe("UserOffboarded", _on_event)
    ev = DomainEvent(
        event_type="UserOffboarded",
        root_tenant_id="t-grp",
        tenant_id="t-p1",
        actor_id="u-admin",
        payload={"user_id": "u-officer"},
    )
    await bus.publish(ev)
    assert len(received) == 1
    assert received[0].payload["user_id"] == "u-officer"
