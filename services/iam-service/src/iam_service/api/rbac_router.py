"""RBAC Permission/Role CRUD, Role Assignment, and What-If Permission Simulator endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession
from tian_auth_sdk.context import ActorType, TenantContext
from tian_auth_sdk.contracts import CompiledAuthzSnapshot, DataScopeType
from tian_auth_sdk.telemetry import get_current_trace_id
from tian_auth_sdk.token import sign_internal_context

from iam_service.api.deps import (
    IAMContainer,
    ensure_authenticated_or_dev,
    ensure_grantable_permissions,
    ensure_same_root,
    ensure_tenant_same_root,
    get_actor_id,
    get_container,
    get_optional_actor_ctx,
    get_session,
    is_platform_superadmin,
    require_actor_ctx,
    require_permission,
    require_platform_superadmin,
    resolve_scoped_root_tenant_id,
)
from iam_service.schemas.rbac import (
    PermissionCreate,
    PermissionOut,
    RoleCreate,
    RoleDataScopeInput,
    RoleMenusUpdate,
    RoleOut,
    RoleUpdate,
    SimulatePermissionRequest,
    SimulatePermissionResponse,
    UserRoleAssignRequest,
    UserRoleOut,
)

router = APIRouter(prefix="/api/v1", tags=["rbac"])


class MeSnapshotResponse(BaseModel):
    snapshot: CompiledAuthzSnapshot
    internal_context_token: str
    signed_internal_context: str
    context: TenantContext


@router.post("/permissions", response_model=PermissionOut, status_code=201)
async def create_permission(
    payload: PermissionCreate,
    _ctx: TenantContext = Depends(require_platform_superadmin),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> PermissionOut:
    perm = await container.rbac_compiler.create_permission(session, payload)
    return PermissionOut.model_validate(perm)


@router.get("/permissions", response_model=list[PermissionOut])
async def list_permissions(
    _ctx: TenantContext | None = Depends(
        require_permission(
            "iam:role:manage",
            "iam:role:create",
            "iam:role:update",
            "iam:governance:manage",
            "iam:simulator:use",
        )
    ),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> list[PermissionOut]:
    # 权限目录供角色编辑/治理模拟使用，低权限账号不得枚举全部权限码
    perms = await container.rbac_compiler.list_permissions(session)
    return [PermissionOut.model_validate(p) for p in perms]


@router.post("/roles", response_model=RoleOut, status_code=201)
async def create_role(
    payload: RoleCreate,
    ctx: TenantContext | None = Depends(
        require_permission("iam:role:create", "iam:role:manage")
    ),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
    actor_id: str = Depends(get_actor_id),
) -> RoleOut:
    tenant = await container.tenant_service.get_tenant(session, payload.tenant_id)
    ensure_same_root(ctx, tenant.root_tenant_id, detail="禁止在其他集团创建角色")
    await ensure_grantable_permissions(container, session, ctx, payload.permission_codes)
    role, perms, scopes = await container.rbac_compiler.create_role(
        session, payload, actor_id=actor_id
    )
    out = RoleOut.model_validate(role)
    out.permission_codes = perms
    out.menu_ids = list(payload.menu_ids or [])
    out.data_scopes = [
        RoleDataScopeInput(
            module_key=s.module_key,
            scope_type=DataScopeType(s.scope_type),
            custom_tenant_ids=list(s.custom_tenant_ids or []),
            custom_dept_ids=list(s.custom_dept_ids or []),
            custom_site_ids=list(s.custom_site_ids or []),
            abac_expr=s.abac_expr,
        )
        for s in scopes
    ]
    return out


def _enrich_role_scopes(
    container: IAMContainer,
    dict_map: dict,
    scopes: list[RoleDataScopeInput],
) -> tuple[list[RoleDataScopeInput], list[str]]:
    labels: list[str] = []
    enriched: list[RoleDataScopeInput] = []
    for s in scopes:
        label, _ = container.dict_service.translate_from_map(
            dict_map, "data_scope", s.scope_type.value
        )
        enriched.append(s.model_copy(update={"scope_type_label": label}))
        if label and label not in labels:
            labels.append(label)
    return enriched, labels


@router.get("/roles", response_model=list[RoleOut])
async def list_roles(
    tenant_id: str | None = Query(default=None),
    root_tenant_id: str | None = Query(default=None),
    ctx: TenantContext | None = Depends(get_optional_actor_ctx),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> list[RoleOut]:
    ensure_authenticated_or_dev(ctx)
    scoped_root = resolve_scoped_root_tenant_id(ctx, root_tenant_id)
    if tenant_id:
        await ensure_tenant_same_root(
            container, session, ctx, tenant_id, detail="禁止跨集团查看角色"
        )
    rows = await container.rbac_compiler.list_roles(
        session, tenant_id=tenant_id, root_tenant_id=scoped_root
    )
    dict_map = await container.dict_service.get_dict_map(session)
    menu_map = await container.rbac_compiler.get_menu_ids_for_roles(
        session, [role.id for role, _, _ in rows]
    )
    out: list[RoleOut] = []
    for role, perms, scopes in rows:
        item = RoleOut.model_validate(role)
        item.permission_codes = perms
        item.menu_ids = menu_map.get(role.id, [])
        item.data_scopes, item.data_scope_labels = _enrich_role_scopes(
            container, dict_map, scopes
        )
        out.append(item)
    return out


@router.get("/roles/{role_id}", response_model=RoleOut)
async def get_role(
    role_id: str,
    ctx: TenantContext | None = Depends(
        require_permission(
            "iam:role:manage",
            "iam:role:create",
            "iam:role:update",
            "iam:role:delete",
            "iam:role:assign_menus",
        )
    ),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> RoleOut:
    role, perms, scopes = await container.rbac_compiler.get_role_details(session, role_id)
    ensure_same_root(ctx, role.root_tenant_id, detail="禁止跨集团查看角色")
    dict_map = await container.dict_service.get_dict_map(session)
    out = RoleOut.model_validate(role)
    out.permission_codes = perms
    out.menu_ids = await container.rbac_compiler.get_role_menu_ids(session, role.id)
    out.data_scopes, out.data_scope_labels = _enrich_role_scopes(
        container, dict_map, scopes
    )
    return out


@router.put("/roles/{role_id}", response_model=RoleOut)
async def update_role(
    role_id: str,
    payload: RoleUpdate,
    ctx: TenantContext | None = Depends(
        require_permission("iam:role:update", "iam:role:manage")
    ),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
    actor_id: str = Depends(get_actor_id),
) -> RoleOut:
    existing, _, _ = await container.rbac_compiler.get_role_details(session, role_id)
    ensure_same_root(ctx, existing.root_tenant_id, detail="禁止修改其他集团角色")
    await ensure_grantable_permissions(container, session, ctx, payload.permission_codes)
    role, perms, scopes, menu_ids = await container.rbac_compiler.update_role(
        session, role_id, payload, actor_id=actor_id
    )
    dict_map = await container.dict_service.get_dict_map(session)
    out = RoleOut.model_validate(role)
    out.permission_codes = perms
    out.menu_ids = menu_ids
    out.data_scopes, out.data_scope_labels = _enrich_role_scopes(
        container, dict_map, scopes
    )
    return out


@router.delete("/roles/{role_id}")
async def delete_role(
    role_id: str,
    ctx: TenantContext | None = Depends(
        require_permission("iam:role:delete", "iam:role:manage")
    ),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
    actor_id: str = Depends(get_actor_id),
) -> dict[str, str]:
    existing, _, _ = await container.rbac_compiler.get_role_details(session, role_id)
    ensure_same_root(ctx, existing.root_tenant_id, detail="禁止删除其他集团角色")
    await container.rbac_compiler.delete_role(session, role_id, actor_id=actor_id)
    return {"id": role_id, "status": "DELETED"}


@router.get("/roles/{role_id}/menus", response_model=dict[str, list[str]])
async def get_role_menus(
    role_id: str,
    ctx: TenantContext | None = Depends(
        require_permission(
            "iam:role:manage", "iam:role:update", "iam:role:assign_menus"
        )
    ),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> dict[str, list[str]]:
    existing, _, _ = await container.rbac_compiler.get_role_details(session, role_id)
    ensure_same_root(ctx, existing.root_tenant_id, detail="禁止跨集团查看角色菜单")
    menu_ids = await container.rbac_compiler.get_role_menu_ids(session, role_id)
    return {"menu_ids": menu_ids}


@router.put("/roles/{role_id}/menus", response_model=dict[str, list[str]])
async def update_role_menus(
    role_id: str,
    payload: RoleMenusUpdate,
    ctx: TenantContext | None = Depends(
        require_permission("iam:role:assign_menus", "iam:role:manage")
    ),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
    actor_id: str = Depends(get_actor_id),
) -> dict[str, list[str]]:
    existing, _, _ = await container.rbac_compiler.get_role_details(session, role_id)
    ensure_same_root(ctx, existing.root_tenant_id, detail="禁止修改其他集团角色菜单")
    menu_ids = await container.rbac_compiler.set_role_menus(
        session, role_id, payload.menu_ids, actor_id=actor_id
    )
    return {"menu_ids": menu_ids}


@router.post("/user-roles", response_model=UserRoleOut, status_code=201)
async def assign_role_to_user(
    payload: UserRoleAssignRequest,
    ctx: TenantContext | None = Depends(
        require_permission("iam:user:assign_roles", "iam:user:manage")
    ),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> UserRoleOut:
    if ctx is not None:
        tenant = await container.tenant_service.get_tenant(session, payload.tenant_id)
        ensure_same_root(ctx, tenant.root_tenant_id, detail="禁止给其他集团用户分配角色")
        # Grantor identity and anti-escalation come from the signed ctx,
        # never from the request body (mirrors PUT /users/{id}/roles).
        payload = payload.model_copy(
            update={
                "grantor_user_id": ctx.user_id,
                "enforce_anti_escalation": payload.enforce_anti_escalation
                or not is_platform_superadmin(ctx),
            }
        )
    assignment = await container.governance_service.assign_role_to_user(session, payload)
    return UserRoleOut.model_validate(assignment)


@router.post("/simulator/evaluate", response_model=SimulatePermissionResponse)
async def simulate_permission(
    payload: SimulatePermissionRequest,
    _ctx: TenantContext | None = Depends(
        require_permission(
            "iam:simulator:use", "iam:simulator:evaluate", "iam:governance:manage"
        )
    ),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> SimulatePermissionResponse:
    return await container.rbac_compiler.simulate_permission(session, payload)


@router.get("/me/snapshot", response_model=MeSnapshotResponse)
async def get_my_snapshot(
    target_tenant_id: str | None = Query(default=None),
    as_agent: bool = Query(default=False),
    agent_tool_ceiling: list[str] | None = Query(default=None),
    ctx: TenantContext = Depends(require_actor_ctx),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> MeSnapshotResponse:
    """Compile caller's snapshot and mint a zero-trust HMAC-signed X-Internal-Context header."""
    effective_tid = target_tenant_id or ctx.effective_tenant_id
    snapshot = await container.rbac_compiler.compile_snapshot(
        session, ctx.user_id, effective_tid
    )
    allow_subtree = any(ds.allow_subtree_read for ds in snapshot.data_scopes.values())
    active_trace_id = get_current_trace_id() or ctx.trace_id

    if as_agent:
        ceiling = (
            list(agent_tool_ceiling)
            if agent_tool_ceiling is not None
            else ["mcp:hazard:list", "mcp:hazard:draft", "mcp:hazard:close_major"]
        )
        effective_ctx = TenantContext(
            user_id=snapshot.user_id,
            actor_tenant_id=snapshot.actor_tenant_id,
            effective_tenant_id=snapshot.effective_tenant_id,
            root_tenant_id=snapshot.root_tenant_id,
            effective_tenant_path=snapshot.effective_tenant_path,
            db_shard_key=snapshot.db_shard_key,
            perm_version=snapshot.perm_version,
            trace_id=active_trace_id,
            actor_type=ActorType.AI_AGENT,
            allow_subtree_read=allow_subtree,
            acting_on_behalf_of=snapshot.user_id,
            agent_tool_ceiling=ceiling,
        )
    else:
        effective_ctx = TenantContext(
            user_id=snapshot.user_id,
            actor_tenant_id=snapshot.actor_tenant_id,
            effective_tenant_id=snapshot.effective_tenant_id,
            root_tenant_id=snapshot.root_tenant_id,
            effective_tenant_path=snapshot.effective_tenant_path,
            db_shard_key=snapshot.db_shard_key,
            perm_version=snapshot.perm_version,
            trace_id=active_trace_id,
            actor_type=ctx.actor_type,
            allow_subtree_read=allow_subtree,
            write_tenant_id=ctx.write_tenant_id,
            acting_on_behalf_of=ctx.acting_on_behalf_of,
            agent_tool_ceiling=ctx.agent_tool_ceiling,
        )

    signed = sign_internal_context(effective_ctx, container.settings.internal_context_secret)
    return MeSnapshotResponse(
        snapshot=snapshot,
        internal_context_token=signed,
        signed_internal_context=signed,
        context=effective_ctx,
    )
