"""RBAC 编译器：授权快照（CompiledAuthzSnapshot）编译、权限模拟与角色/权限 CRUD。"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from tian_auth_sdk.contracts import (
    CompiledAuthzSnapshot,
    DataScopeType,
    FieldVisibility,
    ModuleDataScope,
    most_restrictive_visibility,
)
from tian_auth_sdk.pep import AuthzDeniedError
from tian_auth_sdk.telemetry import SpanKind, TraceExporter, start_span

from iam_service.exceptions import (
    ConflictError,
    CrossTenantAccessError,
    ForbiddenError,
    IAMError,
    NotFoundError,
    ValidationError,
)
from iam_service.models.governance import Delegation, DelegationStatus, SoDRule, SoDRuleType
from iam_service.models.rbac import Permission, Role, RoleDataScope, RolePermission, UserRole
from iam_service.models.system import Menu, RoleMenu
from iam_service.models.tenant import Tenant, TenantStatus
from iam_service.models.user import User, UserPermVersion, UserStatus, UserType
from iam_service.schemas.rbac import (
    PermissionCreate,
    RoleCreate,
    RoleDataScopeInput,
    RoleUpdate,
    SimulatePermissionRequest,
    SimulatePermissionResponse,
    SimulationStep,
)
from iam_service.security import ensure_utc, is_path_within, utc_now
from iam_service.services.audit_service import AuditService
from iam_service.services.org_service import OrgService, get_valid_abac_certs
from iam_service.services.tenant_service import TenantService

DATA_SCOPE_RANK: dict[DataScopeType, int] = {
    DataScopeType.SELF: 0,
    DataScopeType.SELF_AND_PARTICIPANT: 1,
    DataScopeType.DEPT: 2,
    DataScopeType.DEPT_SUBTREE: 3,
    DataScopeType.SITE_GRID: 4,
    DataScopeType.CUSTOM: 5,
    DataScopeType.TENANT: 6,
    DataScopeType.TENANT_SUBTREE: 7,
}


def _perm_matches_module(perm: Permission, scope_modules: list[str]) -> bool:
    """Check whether a permission falls within delegated module filters."""
    if not scope_modules or "*" in scope_modules:
        return True
    parts = perm.code.split(":")
    module_from_code = parts[1] if len(parts) >= 2 else parts[0]
    for mod in scope_modules:
        m = mod.strip().lower()
        if not m:
            continue
        if (
            m == "*"
            or m == module_from_code.lower()
            or m == perm.service_name.lower()
            or perm.code.lower().startswith(f"ehs:{m}:")
            or perm.code.lower().startswith(f"mcp:{m}:")
            or perm.code.lower() == m
        ):
            return True
    return False


def _merge_field_policies(
    role_policies: list[dict[str, Any]],
) -> dict[str, dict[str, FieldVisibility] | FieldVisibility]:
    """Merge field_mask_policy dicts across roles using most-restrictive-wins precedence."""
    merged: dict[str, dict[str, FieldVisibility] | FieldVisibility] = {}

    for policy in role_policies:
        if not policy:
            continue
        for key, value in policy.items():
            if isinstance(value, dict):
                existing = merged.get(key)
                if not isinstance(existing, dict):
                    existing = {}
                    merged[key] = existing
                for field_name, vis_raw in value.items():
                    vis = FieldVisibility(vis_raw)
                    if field_name in existing:
                        existing[field_name] = most_restrictive_visibility(
                            existing[field_name], vis
                        )
                    else:
                        existing[field_name] = vis
            else:
                vis = FieldVisibility(value)
                existing_top = merged.get(key)
                if isinstance(existing_top, FieldVisibility):
                    merged[key] = most_restrictive_visibility(existing_top, vis)
                else:
                    merged[key] = vis
    return merged


def _check_delegation_certs(
    delegation: Delegation,
    delegator_valid_certs: dict[str, Any],
    delegatee_valid_certs: dict[str, Any],
) -> bool:
    """Return True if delegatee satisfies delegation's certification parity requirement."""
    if not delegation.require_same_cert:
        return True
    required_keys = list(delegation.required_cert_keys or [])
    if not required_keys:
        required_keys = list(delegator_valid_certs.keys())
    return all(cert_key in delegatee_valid_certs for cert_key in required_keys)


class RBACCompilerService:
    """权限/角色管理与授权快照编译、权限模拟。

    快照编译是每个管理端点守卫、菜单、登录与内部快照端点的
    热路径（实测一次约 21 次查询），故在 compile_snapshot 入口
    做进程内缓存：命中时只做 1 次 perm_version 校验查询，权限
    变更 bump 版本后立即失效（跨进程同样成立，因为校验查库）；
    未 bump 的变更（租户状态、代理/证书时间窗口到期等）由短
    TTL 界定陈旧窗口；冷启动/过期单飞防击穿；返回值深拷贝，
    调用方篡改不污染缓存。显式 now（模拟）与带未提交变更的
    会话绕过缓存；平台超管快照不缓存——其 perm_version 键在
    用户所属 root 而快照 root 是目标集团，版本校验对不上，
    且超管守卫本就短路放行、编译频率低。
    """

    def __init__(
        self,
        tenant_service: TenantService,
        org_service: OrgService,
        audit_service: AuditService,
        trace_exporter: TraceExporter | None = None,
        *,
        snapshot_cache_ttl_seconds: float = 10.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.tenants = tenant_service
        self.org = org_service
        self.audit = audit_service
        self.trace_exporter = trace_exporter
        self._snapshot_cache_ttl_seconds = snapshot_cache_ttl_seconds
        self._clock = clock
        # (user_id, target_tenant_id) -> (快照, 过期时刻)
        self._snapshot_cache: dict[tuple[str, str], tuple[CompiledAuthzSnapshot, float]] = {}
        # 单飞锁及引用计数（引用归零即回收，避免锁表无界增长）
        self._snapshot_locks: dict[tuple[str, str], list[Any]] = {}

    def invalidate_snapshot_cache(self, user_id: str | None = None) -> None:
        """失效快照缓存：指定用户只清该用户，否则全清。"""
        if user_id is None:
            self._snapshot_cache.clear()
            return
        for key in [k for k in self._snapshot_cache if k[0] == user_id]:
            self._snapshot_cache.pop(key, None)

    # ---- Permission & Role Catalog CRUD ----

    async def create_permission(
        self,
        session: AsyncSession,
        payload: PermissionCreate,
    ) -> Permission:
        existing = await session.execute(
            select(Permission).where(Permission.code == payload.code)
        )
        if existing.scalar_one_or_none() is not None:
            raise ConflictError(f"Permission '{payload.code}' already exists.")
        perm = Permission(
            code=payload.code,
            service_name=payload.service_name,
            perm_type=payload.perm_type.value,
            risk_tier=payload.risk_tier.value,
            package_feature_key=payload.package_feature_key,
            description=payload.description,
        )
        session.add(perm)
        await session.flush()
        return perm

    async def list_permissions(self, session: AsyncSession) -> list[Permission]:
        res = await session.execute(select(Permission).order_by(Permission.code.asc()))
        return list(res.scalars().all())

    async def create_role(
        self,
        session: AsyncSession,
        payload: RoleCreate,
        *,
        actor_id: str = "system",
    ) -> tuple[Role, list[str], list[RoleDataScope]]:
        tenant = await self.tenants.get_tenant(session, payload.tenant_id)
        existing = await session.execute(
            select(Role).where(Role.tenant_id == tenant.id, Role.code == payload.code)
        )
        if existing.scalar_one_or_none() is not None:
            raise ConflictError(f"Role code '{payload.code}' already exists in tenant.")

        # Validate field_mask_policy values upfront
        _merge_field_policies([payload.field_mask_policy])

        role = Role(
            tenant_id=tenant.id,
            root_tenant_id=tenant.root_tenant_id,
            code=payload.code,
            name=payload.name,
            is_template=payload.is_template,
            field_mask_policy=dict(payload.field_mask_policy),
            is_system=payload.is_system,
            description=payload.description,
        )
        session.add(role)
        await session.flush()

        linked_codes: list[str] = []
        if payload.permission_codes:
            perm_res = await session.execute(
                select(Permission).where(Permission.code.in_(payload.permission_codes))
            )
            perms_by_code = {p.code: p for p in perm_res.scalars().all()}
            missing = [c for c in payload.permission_codes if c not in perms_by_code]
            if missing:
                raise ValidationError(f"Unknown permission codes: {missing}")
            for code in dict.fromkeys(payload.permission_codes):
                session.add(RolePermission(role_id=role.id, permission_id=perms_by_code[code].id))
                linked_codes.append(code)

        created_scopes: list[RoleDataScope] = []
        for ds in payload.data_scopes:
            scope_row = RoleDataScope(
                role_id=role.id,
                module_key=ds.module_key,
                scope_type=ds.scope_type.value,
                custom_tenant_ids=list(ds.custom_tenant_ids),
                custom_dept_ids=list(ds.custom_dept_ids),
                custom_site_ids=list(ds.custom_site_ids),
                abac_expr=dict(ds.abac_expr) if ds.abac_expr else None,
            )
            session.add(scope_row)
            created_scopes.append(scope_row)

        if payload.menu_ids:
            menu_res = await session.execute(
                select(Menu).where(Menu.id.in_(payload.menu_ids))
            )
            valid_menus = {m.id for m in menu_res.scalars().all()}
            for mid in dict.fromkeys(payload.menu_ids):
                if mid in valid_menus:
                    session.add(RoleMenu(role_id=role.id, menu_id=mid))

        await session.flush()

        await self.audit.append_log(
            session,
            tenant_id=tenant.id,
            root_tenant_id=tenant.root_tenant_id,
            actor_id=actor_id,
            action="rbac.role.create",
            resource_type="role",
            resource_id=role.id,
            after_snapshot={
                "code": role.code,
                "is_template": role.is_template,
                "permission_codes": linked_codes,
                "data_scopes": [s.scope_type for s in created_scopes],
            },
        )
        return role, linked_codes, created_scopes

    async def get_role_details(
        self,
        session: AsyncSession,
        role_id: str,
    ) -> tuple[Role, list[str], list[RoleDataScopeInput]]:
        res = await session.execute(select(Role).where(Role.id == role_id))
        role = res.scalar_one_or_none()
        if role is None:
            raise NotFoundError(f"Role '{role_id}' not found.")

        perm_res = await session.execute(
            select(Permission.code)
            .join(RolePermission, RolePermission.permission_id == Permission.id)
            .where(RolePermission.role_id == role.id)
        )
        perm_codes = sorted(perm_res.scalars().all())

        ds_res = await session.execute(
            select(RoleDataScope).where(RoleDataScope.role_id == role.id)
        )
        scopes = [
            RoleDataScopeInput(
                module_key=s.module_key,
                scope_type=DataScopeType(s.scope_type),
                custom_tenant_ids=list(s.custom_tenant_ids or []),
                custom_dept_ids=list(s.custom_dept_ids or []),
                custom_site_ids=list(s.custom_site_ids or []),
                abac_expr=s.abac_expr,
            )
            for s in ds_res.scalars().all()
        ]
        return role, perm_codes, scopes

    async def get_role_menu_ids(self, session: AsyncSession, role_id: str) -> list[str]:
        res = await session.execute(
            select(RoleMenu.menu_id).where(RoleMenu.role_id == role_id)
        )
        return sorted(res.scalars().all())

    async def get_menu_ids_for_roles(
        self,
        session: AsyncSession,
        role_ids: list[str],
    ) -> dict[str, list[str]]:
        if not role_ids:
            return {}
        res = await session.execute(
            select(RoleMenu.role_id, RoleMenu.menu_id).where(RoleMenu.role_id.in_(role_ids))
        )
        out: dict[str, list[str]] = {rid: [] for rid in role_ids}
        for rid, mid in res.all():
            out.setdefault(rid, []).append(mid)
        return out

    async def set_role_menus(
        self,
        session: AsyncSession,
        role_id: str,
        menu_ids: list[str],
        *,
        actor_id: str = "system",
    ) -> list[str]:
        res = await session.execute(select(Role).where(Role.id == role_id))
        role = res.scalar_one_or_none()
        if role is None:
            raise NotFoundError(f"Role '{role_id}' not found.")

        cleaned = list(dict.fromkeys(mid for mid in menu_ids if mid))
        valid_ids: list[str] = []
        if cleaned:
            m_res = await session.execute(select(Menu.id).where(Menu.id.in_(cleaned)))
            existing_set = set(m_res.scalars().all())
            missing = [mid for mid in cleaned if mid not in existing_set]
            if missing:
                raise ValidationError(f"Unknown menu_ids: {missing}")
            valid_ids = cleaned

        old_rows = list(
            (await session.execute(select(RoleMenu).where(RoleMenu.role_id == role.id)))
            .scalars()
            .all()
        )
        for row in old_rows:
            await session.delete(row)
        await session.flush()

        for mid in valid_ids:
            session.add(RoleMenu(role_id=role.id, menu_id=mid))
        await session.flush()

        # Bump perm_version for users holding this role so cached snapshots refresh immediately
        ur_res = await session.execute(
            select(UserRole.user_id).where(UserRole.role_id == role.id)
        )
        for uid in set(ur_res.scalars().all()):
            await self.bump_perm_version(session, uid, role.root_tenant_id)

        await self.audit.append_log(
            session,
            tenant_id=role.tenant_id,
            root_tenant_id=role.root_tenant_id,
            actor_id=actor_id,
            action="rbac.role.menus.update",
            resource_type="role",
            resource_id=role.id,
            after_snapshot={"menu_count": len(valid_ids)},
        )
        return valid_ids

    async def update_role(
        self,
        session: AsyncSession,
        role_id: str,
        payload: RoleUpdate,
        *,
        actor_id: str = "system",
    ) -> tuple[Role, list[str], list[RoleDataScopeInput], list[str]]:
        res = await session.execute(select(Role).where(Role.id == role_id))
        role = res.scalar_one_or_none()
        if role is None:
            raise NotFoundError(f"Role '{role_id}' not found.")

        if payload.name is not None:
            role.name = payload.name.strip()
        if payload.description is not None:
            role.description = payload.description
        if payload.is_template is not None:
            role.is_template = payload.is_template
        if payload.field_mask_policy is not None:
            _merge_field_policies([payload.field_mask_policy])
            role.field_mask_policy = dict(payload.field_mask_policy)

        if payload.permission_codes is not None:
            old_rps = list(
                (
                    await session.execute(
                        select(RolePermission).where(RolePermission.role_id == role.id)
                    )
                )
                .scalars()
                .all()
            )
            for row in old_rps:
                await session.delete(row)
            await session.flush()
            if payload.permission_codes:
                perm_res = await session.execute(
                    select(Permission).where(Permission.code.in_(payload.permission_codes))
                )
                perms_by_code = {p.code: p for p in perm_res.scalars().all()}
                missing = [c for c in payload.permission_codes if c not in perms_by_code]
                if missing:
                    raise ValidationError(f"Unknown permission codes: {missing}")
                for code in dict.fromkeys(payload.permission_codes):
                    session.add(
                        RolePermission(role_id=role.id, permission_id=perms_by_code[code].id)
                    )

        if payload.data_scopes is not None:
            old_ds = list(
                (
                    await session.execute(
                        select(RoleDataScope).where(RoleDataScope.role_id == role.id)
                    )
                )
                .scalars()
                .all()
            )
            for row in old_ds:
                await session.delete(row)
            await session.flush()
            for ds in payload.data_scopes:
                session.add(
                    RoleDataScope(
                        role_id=role.id,
                        module_key=ds.module_key,
                        scope_type=ds.scope_type.value,
                        custom_tenant_ids=list(ds.custom_tenant_ids),
                        custom_dept_ids=list(ds.custom_dept_ids),
                        custom_site_ids=list(ds.custom_site_ids),
                        abac_expr=dict(ds.abac_expr) if ds.abac_expr else None,
                    )
                )

        if payload.menu_ids is not None:
            await self.set_role_menus(session, role.id, payload.menu_ids, actor_id=actor_id)

        await session.flush()

        # Bump perm_version for users holding this role
        ur_res = await session.execute(
            select(UserRole.user_id).where(UserRole.role_id == role.id)
        )
        for uid in set(ur_res.scalars().all()):
            await self.bump_perm_version(session, uid, role.root_tenant_id)

        await self.audit.append_log(
            session,
            tenant_id=role.tenant_id,
            root_tenant_id=role.root_tenant_id,
            actor_id=actor_id,
            action="rbac.role.update",
            resource_type="role",
            resource_id=role.id,
            after_snapshot={"name": role.name, "code": role.code},
        )
        role_obj, perm_codes, scopes = await self.get_role_details(session, role.id)
        menu_ids = await self.get_role_menu_ids(session, role.id)
        return role_obj, perm_codes, scopes, menu_ids

    async def delete_role(
        self,
        session: AsyncSession,
        role_id: str,
        *,
        actor_id: str = "system",
    ) -> None:
        res = await session.execute(select(Role).where(Role.id == role_id))
        role = res.scalar_one_or_none()
        if role is None:
            raise NotFoundError(f"Role '{role_id}' not found.")
        if role.is_system:
            raise ValidationError(
                f"System role '{role.code}' cannot be deleted.",
                status_code=400,
            )

        ur_res = await session.execute(
            select(UserRole.user_id).where(UserRole.role_id == role.id)
        )
        affected_users = set(ur_res.scalars().all())
        tenant_id, root_id, code = role.tenant_id, role.root_tenant_id, role.code

        # Explicit child cleanup (safe even on SQLite without PRAGMA foreign_keys=ON)
        for model in (UserRole, RoleMenu, RolePermission, RoleDataScope):
            rows = list(
                (await session.execute(select(model).where(model.role_id == role.id)))
                .scalars()
                .all()
            )
            for row in rows:
                await session.delete(row)
        await session.flush()

        await session.delete(role)
        await session.flush()

        for uid in affected_users:
            await self.bump_perm_version(session, uid, root_id)

        await self.audit.append_log(
            session,
            tenant_id=tenant_id,
            root_tenant_id=root_id,
            actor_id=actor_id,
            action="rbac.role.delete",
            resource_type="role",
            resource_id=role_id,
            before_snapshot={"code": code},
        )

    async def list_roles(
        self,
        session: AsyncSession,
        *,
        tenant_id: str | None = None,
        root_tenant_id: str | None = None,
    ) -> list[tuple[Role, list[str], list[RoleDataScopeInput]]]:
        """List roles with their permissions and 8-level data scopes."""
        stmt = select(Role)
        if tenant_id:
            stmt = stmt.where(Role.tenant_id == tenant_id)
        if root_tenant_id:
            stmt = stmt.where(Role.root_tenant_id == root_tenant_id)
        stmt = stmt.order_by(Role.created_at.asc(), Role.code.asc())
        roles = list((await session.execute(stmt)).scalars().all())
        if not roles:
            return []

        role_ids = [r.id for r in roles]
        perms_by_role, scopes_by_role = await self._load_roles_permissions_and_scopes(
            session, role_ids
        )
        results: list[tuple[Role, list[str], list[RoleDataScopeInput]]] = []
        for role in roles:
            perm_codes = sorted(p.code for p in perms_by_role.get(role.id, []))
            scopes = [
                RoleDataScopeInput(
                    module_key=s.module_key,
                    scope_type=DataScopeType(s.scope_type),
                    custom_tenant_ids=list(s.custom_tenant_ids or []),
                    custom_dept_ids=list(s.custom_dept_ids or []),
                    custom_site_ids=list(s.custom_site_ids or []),
                    abac_expr=s.abac_expr,
                )
                for s in scopes_by_role.get(role.id, [])
            ]
            results.append((role, perm_codes, scopes))
        return results

    # ---- Perm Version Helpers ----

    async def get_perm_version(
        self,
        session: AsyncSession,
        user_id: str,
        root_tenant_id: str,
    ) -> int:
        res = await session.execute(
            select(UserPermVersion).where(
                UserPermVersion.user_id == user_id,
                UserPermVersion.root_tenant_id == root_tenant_id,
            )
        )
        row = res.scalar_one_or_none()
        return row.perm_version if row is not None else 1

    async def bump_perm_version(
        self,
        session: AsyncSession,
        user_id: str,
        root_tenant_id: str,
    ) -> int:
        res = await session.execute(
            select(UserPermVersion).where(
                UserPermVersion.user_id == user_id,
                UserPermVersion.root_tenant_id == root_tenant_id,
            )
        )
        row = res.scalar_one_or_none()
        if row is None:
            row = UserPermVersion(
                user_id=user_id,
                root_tenant_id=root_tenant_id,
                perm_version=2,
            )
            session.add(row)
        else:
            row.perm_version += 1
        await session.flush()
        # 本进程快照缓存立即失效（事务若回滚也只是多一次重编译）；
        # 其他进程靠命中时的 perm_version 查库校验失效。
        self.invalidate_snapshot_cache(user_id)
        try:
            from tian_auth_sdk.revocation import get_revocation_store

            await get_revocation_store().set_min_perm_version(user_id, root_tenant_id, row.perm_version)
        except Exception:
            pass
        return row.perm_version

    # ---- Internal Role & Scope Gathering ----

    async def _get_active_user_roles_for_target(
        self,
        session: AsyncSession,
        user_id: str,
        target_tenant: Tenant,
        *,
        now: datetime,
    ) -> list[tuple[UserRole, Role]]:
        res = await session.execute(
            select(UserRole, Role)
            .join(Role, Role.id == UserRole.role_id)
            .where(UserRole.user_id == user_id)
        )
        matched: list[tuple[UserRole, Role]] = []
        for ur, role in res.all():
            if role.root_tenant_id != target_tenant.root_tenant_id:
                continue
            exp = ensure_utc(ur.expires_at)
            if exp is not None and exp <= now:
                continue
            if not is_path_within(target_tenant.path, ur.granted_scope_path):
                continue
            # If drilling down from an ancestor path, target tenant must allow group drill-down
            if target_tenant.path != ur.granted_scope_path and not target_tenant.allow_group_drilldown:
                continue
            matched.append((ur, role))
        return matched

    async def _load_roles_permissions_and_scopes(
        self,
        session: AsyncSession,
        role_ids: list[str],
    ) -> tuple[dict[str, list[Permission]], dict[str, list[RoleDataScope]]]:
        if not role_ids:
            return {}, {}

        rp_res = await session.execute(
            select(RolePermission.role_id, Permission)
            .join(Permission, Permission.id == RolePermission.permission_id)
            .where(RolePermission.role_id.in_(role_ids))
        )
        perms_by_role: dict[str, list[Permission]] = {rid: [] for rid in role_ids}
        for role_id, perm in rp_res.all():
            perms_by_role.setdefault(role_id, []).append(perm)

        ds_res = await session.execute(
            select(RoleDataScope).where(RoleDataScope.role_id.in_(role_ids))
        )
        scopes_by_role: dict[str, list[RoleDataScope]] = {rid: [] for rid in role_ids}
        for scope in ds_res.scalars().all():
            scopes_by_role.setdefault(scope.role_id, []).append(scope)

        return perms_by_role, scopes_by_role

    async def _compile_module_data_scopes(
        self,
        session: AsyncSession,
        user: User,
        target_tenant: Tenant,
        raw_scopes: list[RoleDataScope],
    ) -> dict[str, ModuleDataScope]:
        """Compile and merge 8-level ModuleDataScope per module (widest scope wins)."""
        by_module: dict[str, list[RoleDataScope]] = {}
        for scope in raw_scopes:
            by_module.setdefault(scope.module_key, []).append(scope)

        compiled: dict[str, ModuleDataScope] = {}
        user_depts = [d for d in [user.dept_id, *(user.extra_dept_ids or [])] if d]
        user_sites = [s for s in (user.site_ids or []) if s]

        for module_key, scope_list in by_module.items():
            best_type = DataScopeType.SELF
            allow_subtree_read = False
            allowed_tenant_ids: set[str] = set()
            allowed_tenant_path_prefix: str | None = None
            allowed_dept_ids: set[str] = set()
            allowed_site_ids: set[str] = set()
            include_self = True

            for ds in scope_list:
                stype = DataScopeType(ds.scope_type)
                if DATA_SCOPE_RANK[stype] > DATA_SCOPE_RANK[best_type]:
                    best_type = stype

                if stype == DataScopeType.TENANT_SUBTREE:
                    descendants = await self.tenants.list_descendants(
                        session,
                        target_tenant.id,
                        include_self=True,
                        active_only=True,
                        require_drilldown_enabled=True,
                    )
                    allow_subtree_read = True
                    allowed_tenant_path_prefix = target_tenant.path
                    allowed_tenant_ids.update(t.id for t in descendants)
                elif stype == DataScopeType.TENANT:
                    allowed_tenant_ids.add(target_tenant.id)
                elif stype == DataScopeType.SITE_GRID:
                    allowed_tenant_ids.add(target_tenant.id)
                    seed_sites = list(user_sites) + list(ds.custom_site_ids or [])
                    resolved_sites = await self.org.resolve_site_grid_subtree(
                        session, target_tenant.id, seed_sites
                    )
                    allowed_site_ids.update(resolved_sites)
                elif stype == DataScopeType.DEPT_SUBTREE:
                    allowed_tenant_ids.add(target_tenant.id)
                    seed_depts = list(user_depts) + list(ds.custom_dept_ids or [])
                    resolved_depts = await self.org.resolve_department_subtree(
                        session, target_tenant.id, seed_depts
                    )
                    allowed_dept_ids.update(resolved_depts)
                elif stype == DataScopeType.DEPT:
                    allowed_tenant_ids.add(target_tenant.id)
                    allowed_dept_ids.update(user_depts)
                    allowed_dept_ids.update(ds.custom_dept_ids or [])
                elif stype == DataScopeType.CUSTOM:
                    if ds.custom_tenant_ids:
                        # Ensure every custom tenant belongs to the same root_tenant_id
                        ct_res = await session.execute(
                            select(Tenant).where(
                                Tenant.id.in_(ds.custom_tenant_ids),
                                Tenant.root_tenant_id == target_tenant.root_tenant_id,
                                Tenant.status == TenantStatus.ACTIVE.value,
                            )
                        )
                        allowed_tenant_ids.update(t.id for t in ct_res.scalars().all())
                    else:
                        allowed_tenant_ids.add(target_tenant.id)
                    if ds.custom_dept_ids:
                        resolved_depts = await self.org.resolve_department_subtree(
                            session, target_tenant.id, list(ds.custom_dept_ids)
                        )
                        allowed_dept_ids.update(resolved_depts)
                    if ds.custom_site_ids:
                        resolved_sites = await self.org.resolve_site_grid_subtree(
                            session, target_tenant.id, list(ds.custom_site_ids)
                        )
                        allowed_site_ids.update(resolved_sites)
                else:
                    # SELF or SELF_AND_PARTICIPANT
                    allowed_tenant_ids.add(target_tenant.id)
                    include_self = True

            if not allowed_tenant_ids:
                allowed_tenant_ids.add(target_tenant.id)

            compiled[module_key] = ModuleDataScope(
                scope_type=best_type,
                allow_subtree_read=allow_subtree_read,
                allowed_tenant_ids=sorted(allowed_tenant_ids),
                allowed_tenant_path_prefix=allowed_tenant_path_prefix,
                allowed_dept_ids=sorted(allowed_dept_ids),
                allowed_site_ids=sorted(allowed_site_ids),
                include_self=include_self,
            )

        return compiled

    # ---- Primary Snapshot Compiler ----

    async def _get_valid_cached_snapshot(
        self,
        session: AsyncSession,
        key: tuple[str, str],
    ) -> CompiledAuthzSnapshot | None:
        """取缓存快照：未过期且 perm_version 与库中一致才算命中。

        版本校验只查 1 次库，是命中路径的全部成本；版本不一致
        （权限已变更）或已过期则 evict 并返回 None 走重编译。
        """
        entry = self._snapshot_cache.get(key)
        if entry is None:
            return None
        snapshot, expires_at = entry
        if self._clock() >= expires_at:
            self._snapshot_cache.pop(key, None)
            return None
        current_version = await self.get_perm_version(
            session, snapshot.user_id, snapshot.root_tenant_id
        )
        if current_version != snapshot.perm_version:
            self._snapshot_cache.pop(key, None)
            return None
        return snapshot.model_copy(deep=True)

    async def compile_snapshot(
        self,
        session: AsyncSession,
        user_id: str,
        target_tenant_id: str,
        *,
        now: datetime | None = None,
    ) -> CompiledAuthzSnapshot:
        """为 (user_id, target_tenant_id) 编译自包含授权快照（带缓存，见类说明）。"""
        async with start_span(
            "rbac.compile_snapshot",
            service_name="iam-service",
            kind=SpanKind.INTERNAL,
            exporter=self.trace_exporter,
            attributes={"user_id": user_id, "target_tenant_id": target_tenant_id},
        ) as span:
            # 显式 now 是模拟语义、带未提交变更的会话可能读到未落库
            # 状态，两者都绕过缓存且不回填。
            session_dirty = bool(
                getattr(session, "new", None)
                or getattr(session, "dirty", None)
                or getattr(session, "deleted", None)
            )
            if now is not None or session_dirty:
                snapshot = await self._compile_snapshot_impl(
                    session, user_id, target_tenant_id, now=now
                )
                cache_hit = False
            else:
                key = (user_id, target_tenant_id)
                cached = await self._get_valid_cached_snapshot(session, key)
                if cached is not None:
                    snapshot, cache_hit = cached, True
                else:
                    snapshot, cache_hit = await self._compile_snapshot_single_flight(
                        session, key
                    )
            span.set_attributes(
                {
                    "perm_version": snapshot.perm_version,
                    "action_perms_count": len(snapshot.action_perms),
                    "db_shard_key": snapshot.db_shard_key,
                    "delegated_from_count": len(snapshot.delegated_from),
                    "cache_hit": cache_hit,
                }
            )
            span.set_db_shard_key(snapshot.db_shard_key)
            return snapshot

    async def _compile_snapshot_single_flight(
        self,
        session: AsyncSession,
        key: tuple[str, str],
    ) -> tuple[CompiledAuthzSnapshot, bool]:
        """同 key 并发冷启动只编译一次，其余等待后复用缓存。

        编译抛错（用户停用等）不缓存，等待者依次重试——拒绝
        路径不进缓存，避免把一次拒绝放大成 TTL 内的持续拒绝。
        """
        user_id, target_tenant_id = key
        lock_entry = self._snapshot_locks.get(key)
        if lock_entry is None:
            lock_entry = [asyncio.Lock(), 0]
            self._snapshot_locks[key] = lock_entry
        lock_entry[1] += 1
        try:
            async with lock_entry[0]:
                cached = await self._get_valid_cached_snapshot(session, key)
                if cached is not None:
                    return cached, True
                snapshot = await self._compile_snapshot_impl(
                    session, user_id, target_tenant_id
                )
                # 平台超管快照不缓存（原因见类说明）
                if not snapshot.abac_facts.get("is_super_admin"):
                    self._snapshot_cache[key] = (
                        snapshot.model_copy(deep=True),
                        self._clock() + self._snapshot_cache_ttl_seconds,
                    )
                return snapshot, False
        finally:
            lock_entry[1] -= 1
            if lock_entry[1] <= 0 and self._snapshot_locks.get(key) is lock_entry:
                self._snapshot_locks.pop(key, None)

    async def _compile_snapshot_impl(
        self,
        session: AsyncSession,
        user_id: str,
        target_tenant_id: str,
        *,
        now: datetime | None = None,
    ) -> CompiledAuthzSnapshot:
        ref_time = ensure_utc(now) or utc_now()

        user = await self.org.get_user(session, user_id)
        if user.status != UserStatus.ACTIVE.value:
            raise ForbiddenError(
                f"User '{user.username}' is not active (status={user.status}).",
                code="USER_INACTIVE",
            )

        # Enforce contractor expiry & safety exam even at snapshot compilation time
        if user.user_type == UserType.CONTRACTOR.value:
            if not user.safety_exam_passed:
                raise ForbiddenError(
                    "External contractor has not passed required safety exam.",
                    code="CONTRACTOR_EXAM_REQUIRED",
                )
            valid_until = ensure_utc(user.contractor_valid_until)
            if valid_until is None or valid_until <= ref_time:
                raise ForbiddenError(
                    "External contractor validity window has expired.",
                    code="CONTRACTOR_EXPIRED",
                )

        target_tenant = await self.tenants.get_tenant(session, target_tenant_id)
        if target_tenant.status != TenantStatus.ACTIVE.value:
            raise ForbiddenError(f"Target tenant '{target_tenant.code}' is not active.")

        # Platform Super Admin compiles full permissions on any active tenant (fully audited)
        if user.is_super_admin:
            all_perms = sorted(
                (await session.execute(select(Permission.code))).scalars().all()
            )
            if "*" not in all_perms:
                all_perms.append("*")
            descendants = await self.tenants.list_descendants(
                session, target_tenant.id, include_self=True, active_only=True
            )
            subtree_scope = ModuleDataScope(
                scope_type=DataScopeType.TENANT_SUBTREE,
                allow_subtree_read=True,
                allowed_tenant_ids=sorted(t.id for t in descendants),
                allowed_tenant_path_prefix=target_tenant.path,
                include_self=True,
            )
            valid_user_certs = get_valid_abac_certs(user.abac_certs, now=ref_time)
            valid_user_certs.setdefault("safety_officer", {"valid": True, "level": "L4"})
            abac_facts: dict[str, Any] = {
                "user_type": user.user_type,
                "is_super_admin": True,
                "safety_exam_passed": True,
                "dept_id": user.dept_id,
                "site_ids": list(user.site_ids or []),
                "certs": valid_user_certs,
            }
            for cert_key, cert_val in valid_user_certs.items():
                abac_facts.setdefault(cert_key, cert_val)
            sod_res = await session.execute(
                select(SoDRule).where(
                    SoDRule.root_tenant_id == target_tenant.root_tenant_id,
                    SoDRule.rule_type == SoDRuleType.DYNAMIC_ACTION.value,
                    SoDRule.is_active.is_(True),
                )
            )
            dynamic_sod_rules = [
                {
                    "code": rule.code,
                    "name": rule.name,
                    "conflict_items": list(rule.conflict_items or []),
                    "enforcement_mode": (
                        "WARN" if rule.enforcement_mode == "AUDIT_WARN" else rule.enforcement_mode
                    ),
                }
                for rule in sod_res.scalars().all()
            ]
            perm_version = await self.get_perm_version(
                session, user.id, user.root_tenant_id
            )
            feature_flags = sorted(
                set(target_tenant.feature_flags or []) | {"hazard", "inspection", "ai_copilot"}
            )
            return CompiledAuthzSnapshot(
                user_id=user.id,
                actor_tenant_id=user.tenant_id,
                root_tenant_id=target_tenant.root_tenant_id,
                effective_tenant_id=target_tenant.id,
                effective_tenant_path=target_tenant.path,
                db_shard_key=target_tenant.db_shard_key,
                perm_version=perm_version,
                feature_flags=feature_flags,
                action_perms=all_perms,
                role_codes=[],
                abac_facts=abac_facts,
                data_scopes={
                    "hazard": subtree_scope,
                    "inspection": subtree_scope,
                    "*": subtree_scope,
                },
                field_policies={},
                dynamic_sod_rules=dynamic_sod_rules,
                delegated_from=[],
            )

        if target_tenant.root_tenant_id != user.root_tenant_id:
            raise CrossTenantAccessError(
                "Cross-group authorization denied: user and target tenant have different root_tenant_id."
            )

        # 1. Direct active roles covering target_tenant
        direct_pairs = await self._get_active_user_roles_for_target(
            session, user.id, target_tenant, now=ref_time
        )
        direct_roles = [role for _, role in direct_pairs]

        # 2. Active Delegations granting permissions to this user
        valid_user_certs = get_valid_abac_certs(user.abac_certs, now=ref_time)
        del_res = await session.execute(
            select(Delegation).where(
                Delegation.delegatee_id == user.id,
                Delegation.root_tenant_id == target_tenant.root_tenant_id,
                Delegation.status == DelegationStatus.ACTIVE.value,
            )
        )
        delegated_from: list[str] = []
        delegated_role_entries: list[tuple[Role, list[str]]] = []

        for delegation in del_res.scalars().all():
            v_from = ensure_utc(delegation.valid_from)
            v_until = ensure_utc(delegation.valid_until)
            if v_from is None or v_until is None or not (v_from <= ref_time <= v_until):
                continue

            # Ensure delegation covers target_tenant
            del_tenant = await self.tenants.get_tenant(session, delegation.tenant_id)
            if not is_path_within(target_tenant.path, del_tenant.path):
                continue
            if target_tenant.path != del_tenant.path and not target_tenant.allow_group_drilldown:
                continue

            delegator = await self.org.get_user(session, delegation.delegator_id)
            if delegator.status != UserStatus.ACTIVE.value:
                continue

            delegator_valid_certs = get_valid_abac_certs(delegator.abac_certs, now=ref_time)
            if not _check_delegation_certs(delegation, delegator_valid_certs, valid_user_certs):
                continue

            delegator_pairs = await self._get_active_user_roles_for_target(
                session, delegator.id, target_tenant, now=ref_time
            )
            if delegator_pairs:
                if delegator.id not in delegated_from:
                    delegated_from.append(delegator.id)
                for _, del_role in delegator_pairs:
                    delegated_role_entries.append((del_role, list(delegation.scope_modules or [])))

        # 3. Ensure user is authorized to enter target_tenant
        if (
            target_tenant.id != user.tenant_id
            and not direct_roles
            and not delegated_role_entries
        ):
            raise CrossTenantAccessError(
                f"User '{user.username}' has no authorized role or delegation covering "
                f"tenant '{target_tenant.code}'."
            )

        # 4. Gather permissions, data scopes, and field policies across direct + delegated roles
        all_role_ids = list(
            dict.fromkeys(
                [r.id for r in direct_roles] + [r.id for r, _ in delegated_role_entries]
            )
        )
        perms_by_role, scopes_by_role = await self._load_roles_permissions_and_scopes(
            session, all_role_ids
        )

        # Also load Menu/Button perm_codes bound via RoleMenu so RoleMenu <-> action_perms stay in sync
        menu_perms_by_role: dict[str, list[str]] = {}
        if all_role_ids:
            rm_res = await session.execute(
                select(RoleMenu.role_id, Menu.perm_code)
                .join(Menu, Menu.id == RoleMenu.menu_id)
                .where(
                    RoleMenu.role_id.in_(all_role_ids),
                    Menu.status == "ACTIVE",
                    Menu.perm_code.is_not(None),
                )
            )
            for rid, pcode in rm_res.all():
                if pcode:
                    menu_perms_by_role.setdefault(rid, []).append(pcode)

        # SaaS package intersection: Tenant.feature_flags ∩ RolePermissions
        feature_flags = sorted(set(target_tenant.feature_flags or []))
        feature_set = set(feature_flags)

        effective_action_perms: set[str] = set()
        effective_scopes: list[RoleDataScope] = []
        role_field_policies: list[dict[str, Any]] = []

        for role in direct_roles:
            for perm in perms_by_role.get(role.id, []):
                if perm.package_feature_key is None or perm.package_feature_key in feature_set:
                    effective_action_perms.add(perm.code)
            for pcode in menu_perms_by_role.get(role.id, []):
                effective_action_perms.add(pcode)
            effective_scopes.extend(scopes_by_role.get(role.id, []))
            if role.field_mask_policy:
                role_field_policies.append(role.field_mask_policy)

        for del_role, scope_modules in delegated_role_entries:
            for perm in perms_by_role.get(del_role.id, []):
                if not _perm_matches_module(perm, scope_modules):
                    continue
                if perm.package_feature_key is None or perm.package_feature_key in feature_set:
                    effective_action_perms.add(perm.code)
            for ds in scopes_by_role.get(del_role.id, []):
                if not scope_modules or "*" in scope_modules or ds.module_key in scope_modules:
                    effective_scopes.append(ds)
            if del_role.field_mask_policy:
                role_field_policies.append(del_role.field_mask_policy)

        # Enforce effective TenantMenu ceiling (including ancestor inheritance) in CompiledAuthzSnapshot
        effective_tenant_menu_ids = await self.tenants.get_effective_tenant_menu_ids(
            session, target_tenant
        )
        if effective_tenant_menu_ids is not None:
            all_menu_rows = (
                await session.execute(
                    select(Menu.id, Menu.perm_code).where(Menu.perm_code.is_not(None))
                )
            ).all()
            allowed_menu_perms = {
                pcode for mid, pcode in all_menu_rows if mid in effective_tenant_menu_ids and pcode
            }
            excluded_menu_perms = {
                pcode
                for mid, pcode in all_menu_rows
                if mid not in effective_tenant_menu_ids and pcode and pcode not in allowed_menu_perms
            }
            effective_action_perms -= excluded_menu_perms

        # 5. Compile 8-level DataScopes
        compiled_data_scopes = await self._compile_module_data_scopes(
            session, user, target_tenant, effective_scopes
        )

        # 6. Merge Field Policies (most restrictive wins: HIDDEN > MASKED > READ_ONLY > READ_WRITE)
        compiled_field_policies = _merge_field_policies(role_field_policies)

        # 6b. Apply Explicit Deny Override rules across ROLE / POSITION / USER
        from sqlalchemy import or_

        from iam_service.models.data_deny import DataDenyRule
        from iam_service.models.system import UserPosition

        pos_ids = list(
            (
                await session.execute(
                    select(UserPosition.position_id).where(UserPosition.user_id == user.id)
                )
            )
            .scalars()
            .all()
        )
        subject_clauses = [
            (DataDenyRule.subject_type == "USER") & (DataDenyRule.subject_id == user.id)
        ]
        all_role_ids_for_deny = [r.id for r in direct_roles] + [r.id for r, _ in delegated_role_entries]
        if all_role_ids_for_deny:
            subject_clauses.append(
                (DataDenyRule.subject_type == "ROLE")
                & (DataDenyRule.subject_id.in_(all_role_ids_for_deny))
            )
        if pos_ids:
            subject_clauses.append(
                (DataDenyRule.subject_type == "POSITION") & (DataDenyRule.subject_id.in_(pos_ids))
            )

        deny_rows = list(
            (
                await session.execute(
                    select(DataDenyRule).where(
                        DataDenyRule.is_enabled.is_(True),
                        or_(*subject_clauses),
                    )
                )
            )
            .scalars()
            .all()
        )
        excluded_tenant_ids: set[str] = set()
        excluded_dept_ids: set[str] = set()
        exclude_conditions: list[dict[str, Any]] = []
        deny_reasons: list[dict[str, Any]] = []
        deny_field_policies: list[dict[str, Any]] = []

        now_utc = utc_now()
        for rule in deny_rows:
            if rule.expires_at is not None and ensure_utc(rule.expires_at) <= now_utc:
                continue
            spec = rule.target_spec or {}
            mod = rule.module_key or "*"
            if rule.rule_type == "ROW_SCOPE":
                t_excl = [str(x) for x in (spec.get("exclude_tenant_ids") or []) if x]
                d_excl = [str(x) for x in (spec.get("exclude_dept_ids") or []) if x]
                excluded_tenant_ids.update(t_excl)
                excluded_dept_ids.update(d_excl)
                for ds_key, ds_obj in compiled_data_scopes.items():
                    if mod == "*" or ds_key == mod:
                        if t_excl and ds_obj.allowed_tenant_ids:
                            ds_obj.allowed_tenant_ids = [
                                tid for tid in ds_obj.allowed_tenant_ids if tid not in excluded_tenant_ids
                            ]
                        if d_excl and ds_obj.allowed_dept_ids:
                            ds_obj.allowed_dept_ids = [
                                did for did in ds_obj.allowed_dept_ids if did not in excluded_dept_ids
                            ]
            elif rule.rule_type == "FIELD":
                raw_fields = spec.get("fields") or {}
                if isinstance(raw_fields, dict) and raw_fields:
                    deny_field_policies.append({mod: raw_fields})
            elif rule.rule_type == "CONDITION":
                expr = str(spec.get("expr") or "").strip()
                if expr:
                    exclude_conditions.append(
                        {
                            "module_key": mod,
                            "expr": expr,
                            "subject_type": rule.subject_type,
                            "reason": rule.reason,
                        }
                    )
            deny_reasons.append(
                {
                    "rule_id": rule.id,
                    "subject_type": rule.subject_type,
                    "subject_id": rule.subject_id,
                    "rule_type": rule.rule_type,
                    "module_key": mod,
                    "reason": rule.reason,
                }
            )

        if deny_field_policies:
            compiled_field_policies = _merge_field_policies(role_field_policies + deny_field_policies)

        # 7. Attach active Dynamic SoD rules
        sod_res = await session.execute(
            select(SoDRule).where(
                SoDRule.root_tenant_id == target_tenant.root_tenant_id,
                SoDRule.rule_type == SoDRuleType.DYNAMIC_ACTION.value,
                SoDRule.is_active.is_(True),
            )
        )
        dynamic_sod_rules = [
            {
                "code": rule.code,
                "name": rule.name,
                "conflict_items": list(rule.conflict_items or []),
                "enforcement_mode": (
                    "WARN" if rule.enforcement_mode == "AUDIT_WARN" else rule.enforcement_mode
                ),
            }
            for rule in sod_res.scalars().all()
        ]

        # 8. Build ABAC facts with expired certs stripped
        abac_facts: dict[str, Any] = {
            "user_type": user.user_type,
            "safety_exam_passed": user.safety_exam_passed,
            "dept_id": user.dept_id,
            "site_ids": list(user.site_ids or []),
            "certs": valid_user_certs,
        }
        # Also expose valid cert keys at top-level for convenience in PEP checks
        for cert_key, cert_val in valid_user_certs.items():
            abac_facts.setdefault(cert_key, cert_val)

        perm_version = await self.get_perm_version(session, user.id, target_tenant.root_tenant_id)

        return CompiledAuthzSnapshot(
            user_id=user.id,
            actor_tenant_id=user.tenant_id,
            root_tenant_id=target_tenant.root_tenant_id,
            effective_tenant_id=target_tenant.id,
            effective_tenant_path=target_tenant.path,
            db_shard_key=target_tenant.db_shard_key,
            perm_version=perm_version,
            feature_flags=feature_flags,
            action_perms=sorted(effective_action_perms),
            role_codes=sorted(
                {r.code for r in direct_roles}
                | {r.code for r, _ in delegated_role_entries}
            ),
            abac_facts=abac_facts,
            data_scopes=compiled_data_scopes,
            field_policies=compiled_field_policies,
            dynamic_sod_rules=dynamic_sod_rules,
            delegated_from=delegated_from,
            excluded_tenant_ids=sorted(excluded_tenant_ids),
            excluded_dept_ids=sorted(excluded_dept_ids),
            exclude_conditions=exclude_conditions,
            deny_reasons=deny_reasons,
        )

    # ---- What-If Permission Simulator ----

    async def simulate_permission(
        self,
        session: AsyncSession,
        req: SimulatePermissionRequest,
        *,
        now: datetime | None = None,
    ) -> SimulatePermissionResponse:
        """Simulate (user, target_tenant, perm_code, resource_attrs) with full decision chain."""
        ref_time = ensure_utc(now) or utc_now()
        chain: list[SimulationStep] = []

        # Step 1: User status & contractor guard
        try:
            user = await self.org.get_user(session, req.user_id)
        except NotFoundError as exc:
            chain.append(SimulationStep(step="user_lookup", passed=False, detail=exc.message))
            return SimulatePermissionResponse(
                allowed=False,
                user_id=req.user_id,
                target_tenant_id=req.target_tenant_id,
                perm_code=req.perm_code,
                decision_reason=exc.message,
                decision_chain=chain,
                effective_perm_version=0,
            )

        if user.status != UserStatus.ACTIVE.value:
            reason = f"User '{user.username}' is inactive (status={user.status})."
            chain.append(SimulationStep(step="user_status", passed=False, detail=reason))
            return SimulatePermissionResponse(
                allowed=False,
                user_id=req.user_id,
                target_tenant_id=req.target_tenant_id,
                perm_code=req.perm_code,
                decision_reason=reason,
                decision_chain=chain,
                effective_perm_version=await self.get_perm_version(
                    session, user.id, user.root_tenant_id
                ),
            )
        chain.append(
            SimulationStep(
                step="user_status",
                passed=True,
                detail=f"User '{user.username}' is ACTIVE ({user.user_type}).",
            )
        )

        # Step 2: Compile snapshot (validates tenant boundary, contractor rules, roles, delegations)
        try:
            snapshot = await self.compile_snapshot(
                session, req.user_id, req.target_tenant_id, now=ref_time
            )
        except IAMError as exc:
            chain.append(SimulationStep(step="tenant_boundary", passed=False, detail=exc.message))
            return SimulatePermissionResponse(
                allowed=False,
                user_id=req.user_id,
                target_tenant_id=req.target_tenant_id,
                perm_code=req.perm_code,
                decision_reason=exc.message,
                decision_chain=chain,
                effective_perm_version=await self.get_perm_version(
                    session, user.id, user.root_tenant_id
                ),
            )

        chain.append(
            SimulationStep(
                step="tenant_boundary",
                passed=True,
                detail=(
                    f"Target tenant '{snapshot.effective_tenant_path}' authorized on shard "
                    f"'{snapshot.db_shard_key}' (delegated_from={snapshot.delegated_from})."
                ),
            )
        )

        # Step 3: SaaS Package Feature Flag Check
        perm_res = await session.execute(
            select(Permission).where(Permission.code == req.perm_code)
        )
        perm_obj = perm_res.scalar_one_or_none()
        if perm_obj is not None and perm_obj.package_feature_key:
            has_pkg = perm_obj.package_feature_key in snapshot.feature_flags
            chain.append(
                SimulationStep(
                    step="package_feature_gate",
                    passed=has_pkg,
                    detail=(
                        f"Feature '{perm_obj.package_feature_key}' enabled on target tenant."
                        if has_pkg
                        else (
                            f"DENIED: Target tenant lacks SaaS package feature "
                            f"'{perm_obj.package_feature_key}'."
                        )
                    ),
                )
            )
            if not has_pkg:
                return SimulatePermissionResponse(
                    allowed=False,
                    user_id=req.user_id,
                    target_tenant_id=req.target_tenant_id,
                    perm_code=req.perm_code,
                    decision_reason=(
                        f"SaaS feature '{perm_obj.package_feature_key}' is not enabled on target tenant."
                    ),
                    decision_chain=chain,
                    effective_perm_version=snapshot.perm_version,
                )
        else:
            chain.append(
                SimulationStep(
                    step="package_feature_gate",
                    passed=True,
                    detail="No additional SaaS feature gate required.",
                )
            )

        # Step 4: RBAC Permission Grant Check
        has_perm = req.perm_code in snapshot.action_perms or "*" in snapshot.action_perms
        chain.append(
            SimulationStep(
                step="rbac_permission_grant",
                passed=has_perm,
                detail=(
                    f"Permission '{req.perm_code}' granted via active roles/delegations."
                    if has_perm
                    else f"DENIED: User does not hold '{req.perm_code}' in compiled action_perms."
                ),
            )
        )
        if not has_perm:
            return SimulatePermissionResponse(
                allowed=False,
                user_id=req.user_id,
                target_tenant_id=req.target_tenant_id,
                perm_code=req.perm_code,
                decision_reason=f"Missing required RBAC permission '{req.perm_code}'.",
                decision_chain=chain,
                effective_perm_version=snapshot.perm_version,
            )

        # Step 5: ABAC Safety Certification Check
        req_cert = req.required_cert_key or req.resource_attrs.get("required_cert_key")
        if req_cert:
            valid_certs = snapshot.abac_facts.get("certs", {})
            has_cert = req_cert in valid_certs
            chain.append(
                SimulationStep(
                    step="abac_cert_check",
                    passed=has_cert,
                    detail=(
                        f"Valid unexpired cert '{req_cert}' verified."
                        if has_cert
                        else f"DENIED: Required safety cert '{req_cert}' is missing or expired."
                    ),
                )
            )
            if not has_cert:
                return SimulatePermissionResponse(
                    allowed=False,
                    user_id=req.user_id,
                    target_tenant_id=req.target_tenant_id,
                    perm_code=req.perm_code,
                    decision_reason=f"Required safety certification '{req_cert}' missing or expired.",
                    decision_chain=chain,
                    effective_perm_version=snapshot.perm_version,
                )
        else:
            chain.append(
                SimulationStep(
                    step="abac_cert_check",
                    passed=True,
                    detail="No specific ABAC certificate required for this simulation.",
                )
            )

        # Step 6: 8-Level DataScope Evaluation against resource_attrs
        mod_scope = snapshot.get_module_scope(req.module_key)
        field_policy = {
            k: v.value for k, v in snapshot.get_field_policy(req.module_key).items()
        }
        scope_dict = mod_scope.model_dump(mode="json") if mod_scope else None

        if mod_scope is not None and req.resource_attrs:
            scope_ok, scope_detail = self._evaluate_resource_against_scope(
                user.id, mod_scope, req.resource_attrs
            )
            chain.append(
                SimulationStep(
                    step="data_scope_match",
                    passed=scope_ok,
                    detail=scope_detail,
                )
            )
            if not scope_ok:
                return SimulatePermissionResponse(
                    allowed=False,
                    user_id=req.user_id,
                    target_tenant_id=req.target_tenant_id,
                    perm_code=req.perm_code,
                    decision_reason=scope_detail,
                    decision_chain=chain,
                    effective_perm_version=snapshot.perm_version,
                    matched_data_scope=scope_dict,
                    applied_field_policy=field_policy,
                )
        else:
            chain.append(
                SimulationStep(
                    step="data_scope_match",
                    passed=True,
                    detail=(
                        f"Compiled scope={mod_scope.scope_type.value}"
                        if mod_scope
                        else "No module data scope constraints provided."
                    ),
                )
            )

        return SimulatePermissionResponse(
            allowed=True,
            user_id=req.user_id,
            target_tenant_id=req.target_tenant_id,
            perm_code=req.perm_code,
            decision_reason="ALLOW: All tenant, package, RBAC, ABAC, and data scope checks passed.",
            decision_chain=chain,
            effective_perm_version=snapshot.perm_version,
            matched_data_scope=scope_dict,
            applied_field_policy=field_policy,
        )

    def _evaluate_resource_against_scope(
        self,
        user_id: str,
        scope: ModuleDataScope,
        attrs: dict[str, Any],
    ) -> tuple[bool, str]:
        res_tenant = attrs.get("tenant_id")
        res_path = attrs.get("tenant_path")
        res_dept = attrs.get("dept_id")
        res_site = attrs.get("site_id")
        res_owner = attrs.get("owner_id") or attrs.get("reporter_id")
        res_participants = set(attrs.get("participant_ids") or [])
        if attrs.get("rectifier_id"):
            res_participants.add(attrs["rectifier_id"])
        if attrs.get("verifier_id"):
            res_participants.add(attrs["verifier_id"])

        # Tenant boundary check
        if scope.scope_type == DataScopeType.TENANT_SUBTREE:
            if res_path and scope.allowed_tenant_path_prefix:
                if not is_path_within(str(res_path), scope.allowed_tenant_path_prefix):
                    return (
                        False,
                        f"Resource tenant_path '{res_path}' is outside subtree "
                        f"'{scope.allowed_tenant_path_prefix}'.",
                    )
            elif res_tenant and scope.allowed_tenant_ids and res_tenant not in scope.allowed_tenant_ids:
                return False, f"Resource tenant_id '{res_tenant}' is not in allowed subtree tenants."
            return True, "Matched TENANT_SUBTREE data scope."

        if res_tenant and scope.allowed_tenant_ids and res_tenant not in scope.allowed_tenant_ids:
            return False, f"Resource tenant_id '{res_tenant}' is outside allowed tenants."

        if scope.scope_type == DataScopeType.TENANT:
            return True, "Matched TENANT data scope."

        if scope.scope_type == DataScopeType.SITE_GRID:
            if res_site and res_site in scope.allowed_site_ids:
                return True, f"Resource site_id '{res_site}' matched SITE_GRID scope."
            if scope.include_self and res_owner == user_id:
                return True, "Resource owned by user (include_self)."
            return False, f"Resource site_id '{res_site}' is not in user's allowed_site_ids."

        if scope.scope_type in (DataScopeType.DEPT, DataScopeType.DEPT_SUBTREE):
            if res_dept and res_dept in scope.allowed_dept_ids:
                return True, f"Resource dept_id '{res_dept}' matched {scope.scope_type.value} scope."
            if scope.include_self and res_owner == user_id:
                return True, "Resource owned by user (include_self)."
            return False, f"Resource dept_id '{res_dept}' is not in user's allowed_dept_ids."

        if scope.scope_type == DataScopeType.CUSTOM:
            if (res_dept and res_dept in scope.allowed_dept_ids) or (
                res_site and res_site in scope.allowed_site_ids
            ):
                return True, "Resource matched CUSTOM data scope."
            if not scope.allowed_dept_ids and not scope.allowed_site_ids:
                return True, "Resource matched CUSTOM tenant scope."
            return False, "Resource did not match CUSTOM dept/site scope."

        if scope.scope_type == DataScopeType.SELF_AND_PARTICIPANT:
            if res_owner == user_id or user_id in res_participants:
                return True, "User is owner or participant (SELF_AND_PARTICIPANT)."
            return False, "User is neither owner nor participant of resource."

        # SELF
        if res_owner is None or res_owner == user_id:
            return True, "Resource matched SELF scope."
        return False, "Resource belongs to another user (SELF scope)."


class IAMDirectSnapshotProvider:
    """In-process SnapshotProvider bridge for wiring iam-service directly into downstream PEPs."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        compiler: RBACCompilerService,
    ) -> None:
        self._session_factory = session_factory
        self._compiler = compiler

    async def get_snapshot(
        self,
        user_id: str,
        effective_tenant_id: str,
        *,
        expected_perm_version: int | None = None,
    ) -> CompiledAuthzSnapshot:
        async with self._session_factory() as session:
            try:
                snapshot = await self._compiler.compile_snapshot(
                    session, user_id, effective_tenant_id
                )
            except IAMError as exc:
                raise AuthzDeniedError(exc.message, code=exc.code) from exc

        if expected_perm_version is not None and snapshot.perm_version < expected_perm_version:
            raise AuthzDeniedError(
                f"Snapshot perm_version {snapshot.perm_version} < expected {expected_perm_version}.",
                code="STALE_SNAPSHOT",
            )
        return snapshot
