"""Divergent adversarial grill-me tests for parent-child multi-tenant AuthZ & edge cases."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import Column, Integer, String, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase
from tian_auth_sdk.context import ActorType, TenantContext
from tian_auth_sdk.contracts import DataScopeType, ModuleDataScope
from tian_auth_sdk.scope_compiler import compile_data_scope_filters
from tian_contracts.workflows import RebacRelationTuple
from tian_kernel.authz import (
    AuthzViolationError,
    HybridAuthzEngine,
    InMemoryRebacProvider,
    evaluate_parent_child_tenant_access,
)


def _make_ctx(
    *,
    user_id: str = "u_1",
    actor_tenant_id: str = "t_grp",
    effective_tenant_id: str = "t_grp",
    root_tenant_id: str = "t_grp",
    path: str = "/t_grp/",
    allow_subtree_read: bool = True,
    write_tenant_id: str | None = None,
    actor_type: ActorType = ActorType.HUMAN,
    obo: str | None = None,
    tool_ceiling: list[str] | None = None,
) -> TenantContext:
    return TenantContext(
        user_id=user_id,
        actor_tenant_id=actor_tenant_id,
        effective_tenant_id=effective_tenant_id,
        root_tenant_id=root_tenant_id,
        effective_tenant_path=path,
        db_shard_key="default",
        perm_version=1,
        trace_id=uuid.uuid4().hex,
        allow_subtree_read=allow_subtree_read,
        write_tenant_id=write_tenant_id,
        actor_type=actor_type,
        acting_on_behalf_of=obo,
        agent_tool_ceiling=tool_ceiling,
    )


def test_grill_root_wildcard_path_and_traversal_attacks_blocked() -> None:
    # 1. Root '/' path MUST NEVER match all tenants
    evil_root = _make_ctx(effective_tenant_id="t_evil", path="/")
    with pytest.raises(AuthzViolationError) as e1:
        evaluate_parent_child_tenant_access(
            evil_root, target_tenant_id="t_victim", target_tenant_path="/t_victim/"
        )
    assert e1.value.code == "INVALID_TENANT_PATH"

    # 2. Path traversal '/t_grp/../t_other/' MUST be rejected
    grp = _make_ctx(effective_tenant_id="t_grp", path="/t_grp/")
    with pytest.raises(AuthzViolationError) as e2:
        evaluate_parent_child_tenant_access(
            grp, target_tenant_id="t_other", target_tenant_path="/t_grp/../t_other/"
        )
    assert e2.value.code == "INVALID_TENANT_PATH"

    # 3. Prefix collision '/t_1/' vs '/t_10/' MUST NOT match
    t1 = _make_ctx(effective_tenant_id="t_1", path="/t_1/")
    with pytest.raises(AuthzViolationError) as e3:
        evaluate_parent_child_tenant_access(t1, target_tenant_id="t_10", target_tenant_path="/t_10/")
    assert e3.value.code == "TENANT_DRILLDOWN_DENIED"


def test_grill_horizontal_sibling_upward_child_and_deep_4_level_hierarchy() -> None:
    # 4-level deep tree: /grp/east/plant1/ws1/
    grp = _make_ctx(effective_tenant_id="grp", path="/grp/", allow_subtree_read=True)
    pol = evaluate_parent_child_tenant_access(
        grp, target_tenant_id="ws1", target_tenant_path="/grp/east/plant1/ws1/"
    )
    assert pol.can_read_subtree is True

    # Sibling plant1 -> plant2 horizontal escalation MUST fail
    plant1 = _make_ctx(effective_tenant_id="plant1", path="/grp/east/plant1/", allow_subtree_read=True)
    with pytest.raises(AuthzViolationError) as sib_err:
        evaluate_parent_child_tenant_access(
            plant1, target_tenant_id="plant2", target_tenant_path="/grp/east/plant2/"
        )
    assert sib_err.value.code == "TENANT_DRILLDOWN_DENIED"

    # Child plant1 -> parent east upward escalation MUST fail
    with pytest.raises(AuthzViolationError) as up_err:
        evaluate_parent_child_tenant_access(plant1, target_tenant_id="east", target_tenant_path="/grp/east/")
    assert up_err.value.code == "TENANT_DRILLDOWN_DENIED"

    # Group with allow_subtree_read=False cannot read child even if child allows drilldown
    grp_no_sub = _make_ctx(effective_tenant_id="grp", path="/grp/", allow_subtree_read=False)
    with pytest.raises(AuthzViolationError) as nosub_err:
        evaluate_parent_child_tenant_access(
            grp_no_sub,
            target_tenant_id="plant1",
            target_tenant_path="/grp/east/plant1/",
            target_allow_group_drilldown=True,
        )
    assert nosub_err.value.code == "TENANT_DRILLDOWN_DENIED"

    # Cross-group completely isolated: /grp_a/ -> /grp_b/
    with pytest.raises(AuthzViolationError):
        evaluate_parent_child_tenant_access(grp, target_tenant_id="grp_b", target_tenant_path="/grp_b/")


def test_grill_explicit_write_pinning_allows_pinned_child_and_blocks_others() -> None:
    pinned_ctx = _make_ctx(
        effective_tenant_id="grp",
        path="/grp/",
        allow_subtree_read=True,
        write_tenant_id="plant1",
    )
    # Writing to explicitly pinned child succeeds
    ok = evaluate_parent_child_tenant_access(
        pinned_ctx,
        target_tenant_id="plant1",
        target_tenant_path="/grp/east/plant1/",
        is_write=True,
    )
    assert ok.pinned_write_tenant_id == "plant1"

    # Writing to unpinned sibling or even parent fails
    with pytest.raises(AuthzViolationError) as e_sib:
        evaluate_parent_child_tenant_access(
            pinned_ctx,
            target_tenant_id="plant2",
            target_tenant_path="/grp/east/plant2/",
            is_write=True,
        )
    assert e_sib.value.code == "WRITE_TENANT_PIN_VIOLATION"


async def test_grill_cross_tenant_rebac_isolation_deny_first_and_ai_obo_sod() -> None:
    rebac = InMemoryRebacProvider()
    engine = HybridAuthzEngine(rebac=rebac)

    # Grant ReBAC approver on rec_1 ONLY in plant1
    await rebac.grant(
        RebacRelationTuple(
            tenant_id="plant1",
            subject="user:u_bob",
            relation="approver",
            object_ref="form_record:rec_1",
        )
    )

    # Same user operating in plant2 MUST NOT inherit plant1's ReBAC grant
    ctx_p2 = _make_ctx(user_id="u_bob", effective_tenant_id="plant2", path="/grp/plant2/")
    with pytest.raises(AuthzViolationError) as e_rebac:
        await engine.authorize(
            ctx_p2,
            permission="forms:record:read",
            granted_permissions=set(),
            object_ref="form_record:rec_1",
            rebac_relation="viewer",
        )
    assert e_rebac.value.code == "PERMISSION_DENIED"

    # Deny-First overrides wildcard '*' AND ReBAC
    ctx_p1 = _make_ctx(user_id="u_bob", effective_tenant_id="plant1", path="/grp/plant1/")
    with pytest.raises(AuthzViolationError) as e_deny:
        await engine.authorize(
            ctx_p1,
            permission="forms:record:delete",
            granted_permissions={"*"},
            denied_permissions={"forms:record:delete"},
            object_ref="form_record:rec_1",
        )
    assert e_deny.value.code == "EXPLICIT_DENY"

    # AI Agent acting OBO u_alice trying to self-approve u_alice's record -> Dynamic SoD blocks!
    ai_self = _make_ctx(
        user_id="agent_99",
        effective_tenant_id="plant1",
        path="/grp/plant1/",
        actor_type=ActorType.AI_AGENT,
        obo="u_alice",
        tool_ceiling=["wf.approve"],
    )
    with pytest.raises(AuthzViolationError) as e_sod:
        await engine.authorize(
            ai_self,
            permission="wf:task:approve",
            granted_permissions={"wf:task:approve"},
            record_creator_id="u_alice",
            enforce_dynamic_sod=True,
            tool_name="wf.approve",
        )
    assert e_sod.value.code == "DYNAMIC_SOD_VIOLATION"

    # AI Agent with empty tool ceiling [] MUST be blocked (not treated as unrestricted!)
    ai_empty_ceil = _make_ctx(
        user_id="agent_99",
        effective_tenant_id="plant1",
        path="/grp/plant1/",
        actor_type=ActorType.AI_AGENT,
        obo="u_bob",
        tool_ceiling=[],
    )
    with pytest.raises(AuthzViolationError) as e_ceil:
        await engine.authorize(
            ai_empty_ceil,
            permission="forms:record:read",
            granted_permissions={"forms:record:read"},
            tool_name="forms.query",
        )
    assert e_ceil.value.code == "AI_TOOL_CEILING_EXCEEDED"

    # AI Agent without OBO human subject MUST be blocked
    ai_no_obo = _make_ctx(
        user_id="agent_99",
        effective_tenant_id="plant1",
        path="/grp/plant1/",
        actor_type=ActorType.AI_AGENT,
        obo=None,
    )
    with pytest.raises(AuthzViolationError) as e_obo:
        await engine.authorize(
            ai_no_obo,
            permission="forms:record:read",
            granted_permissions={"forms:record:read"},
        )
    assert e_obo.value.code == "AI_OBO_REQUIRED"


class _ScopeBase(DeclarativeBase):
    pass


class _ScopedDoc(_ScopeBase):
    __tablename__ = "scoped_docs"
    id = Column(Integer, primary_key=True, autoincrement=True)
    root_tenant_id = Column(String(64), nullable=False)
    tenant_id = Column(String(64), nullable=False)
    tenant_path = Column(String(128), nullable=False)


async def test_grill_sql_like_underscore_and_percent_wildcard_escaping() -> None:
    """Ensure SQL LIKE '_' in 'grp_a' does NOT match 'grpXa.plant1' and '%' does NOT match all."""
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(_ScopeBase.metadata.create_all)

    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as sess:
        sess.add_all(
            [
                _ScopedDoc(root_tenant_id="root1", tenant_id="t1", tenant_path="grp_a"),
                _ScopedDoc(root_tenant_id="root1", tenant_id="t2", tenant_path="grp_a.plant1"),
                _ScopedDoc(root_tenant_id="root1", tenant_id="t3", tenant_path="grpXa.plant1"),
            ]
        )
        await sess.commit()

        ctx = _make_ctx(
            effective_tenant_id="t1",
            root_tenant_id="root1",
            path="grp_a",
            allow_subtree_read=True,
        )
        scope = ModuleDataScope(
            scope_type=DataScopeType.TENANT_SUBTREE,
            allow_subtree_read=True,
            allowed_tenant_path_prefix="grp_a",
        )
        filters = compile_data_scope_filters(_ScopedDoc, scope, ctx)
        rows = (await sess.execute(select(_ScopedDoc).where(*filters))).scalars().all()
        assert sorted(r.tenant_path for r in rows) == ["grp_a", "grp_a.plant1"]

        # Wildcard '%' prefix must NOT match grp_a.plant1 or grpXa.plant1
        evil_scope = ModuleDataScope(
            scope_type=DataScopeType.TENANT_SUBTREE,
            allow_subtree_read=True,
            allowed_tenant_path_prefix="%",
        )
        evil_filters = compile_data_scope_filters(_ScopedDoc, evil_scope, ctx)
        evil_rows = (await sess.execute(select(_ScopedDoc).where(*evil_filters))).scalars().all()
        assert evil_rows == []

    await engine.dispose()
