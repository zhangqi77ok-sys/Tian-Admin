"""Tenant hierarchy, co-located sharding metadata, subtree drill-down, and template push-down service."""

from __future__ import annotations

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from iam_service.config import IAMSettings
from iam_service.exceptions import (
    ConflictError,
    CrossTenantAccessError,
    NotFoundError,
    ValidationError,
)
from iam_service.models.base import new_id
from iam_service.models.rbac import Role, RoleDataScope, RolePermission
from iam_service.models.system import Menu, TenantMenu
from iam_service.models.tenant import IsolationMode, Tenant, TenantStatus
from iam_service.models.user import User, UserPermVersion
from iam_service.schemas.tenant import (
    RoleTemplatePushRequest,
    TenantCreate,
    TenantFeatureFlagsUpdate,
)
from iam_service.security import is_path_within, sanitize_path_label
from iam_service.services.audit_service import AuditService


def normalize_feature_flags(raw: list[str] | dict[str, bool] | None) -> list[str]:
    """Normalize feature flags from either a list of strings or a feature->bool dict."""
    if not raw:
        return []
    if isinstance(raw, dict):
        return sorted({str(k).strip() for k, enabled in raw.items() if enabled and str(k).strip()})
    return sorted({str(item).strip() for item in raw if str(item).strip()})


class TenantService:
    """Manages Group -> Subsidiary -> Plant hierarchy, co-located shards, SaaS packages, and templates."""

    def __init__(self, settings: IAMSettings, audit_service: AuditService) -> None:
        self.settings = settings
        self.audit = audit_service

    async def create_tenant(
        self,
        session: AsyncSession,
        payload: TenantCreate,
        *,
        actor_id: str = "system",
    ) -> Tenant:
        """Create a root Group or child Subsidiary/Plant with auto-computed path, depth, and shard key."""
        existing = await session.execute(select(Tenant).where(Tenant.code == payload.code))
        if existing.scalar_one_or_none() is not None:
            raise ConflictError(f"Tenant code '{payload.code}' already exists.")

        # Resolve sequential tenant_no (1 reserved for platform super-admin tenant)
        if payload.tenant_no is not None:
            dup_no = (
                await session.execute(
                    select(Tenant).where(Tenant.tenant_no == payload.tenant_no)
                )
            ).scalar_one_or_none()
            if dup_no is not None:
                raise ConflictError(f"Tenant number '{payload.tenant_no}' already exists.")
            resolved_tenant_no = payload.tenant_no
        elif payload.is_platform:
            resolved_tenant_no = 1
        else:
            max_no = (await session.execute(select(func.max(Tenant.tenant_no)))).scalar_one()
            resolved_tenant_no = max((max_no or 1), 1) + 1

        tenant_id = new_id()
        label = sanitize_path_label(payload.code)

        if payload.parent_id is None:
            root_tenant_id = tenant_id
            path = label
            depth = 0
            db_shard_key = payload.db_shard_key or self.settings.default_shard_key
            isolation_mode = payload.isolation_mode.value
            feature_flags = normalize_feature_flags(payload.feature_flags)
            vector_namespace = payload.vector_namespace or f"vec_{label}"
        else:
            parent = await self.get_tenant(session, payload.parent_id)
            if parent.status != TenantStatus.ACTIVE.value:
                raise ValidationError("Cannot create child tenant under inactive parent tenant.")

            root_tenant_id = parent.root_tenant_id
            path = f"{parent.path}.{label}"
            depth = parent.depth + 1

            # Co-located sharding invariant: every tenant in a Group tree shares root's db_shard_key
            # so Group drill-down never requires cross-shard distributed joins.
            if (
                payload.db_shard_key
                and payload.db_shard_key != parent.db_shard_key
                and payload.isolation_mode != IsolationMode.DEDICATED_DB
            ):
                raise ValidationError(
                    f"Child tenant must inherit parent db_shard_key '{parent.db_shard_key}' "
                    "for co-located Group sharding."
                )
            db_shard_key = parent.db_shard_key
            isolation_mode = payload.isolation_mode.value
            if payload.feature_flags:
                feature_flags = normalize_feature_flags(payload.feature_flags)
            else:
                feature_flags = list(parent.feature_flags or [])
            vector_namespace = payload.vector_namespace or f"vec_{path.replace('.', '_')}"

        tenant = Tenant(
            id=tenant_id,
            tenant_no=resolved_tenant_no,
            is_platform=payload.is_platform,
            code=payload.code,
            name=payload.name,
            tenant_type=payload.tenant_type.value,
            parent_id=payload.parent_id,
            root_tenant_id=root_tenant_id,
            path=path,
            depth=depth,
            isolation_mode=isolation_mode,
            db_shard_key=db_shard_key,
            schema_name=payload.schema_name,
            vector_namespace=vector_namespace,
            feature_flags=feature_flags,
            allow_group_drilldown=payload.allow_group_drilldown,
            status=TenantStatus.ACTIVE.value,
            quotas=dict(payload.quotas),
        )
        session.add(tenant)
        await session.flush()

        await self.audit.append_log(
            session,
            tenant_id=tenant.id,
            root_tenant_id=tenant.root_tenant_id,
            actor_id=actor_id,
            action="tenant.create",
            resource_type="tenant",
            resource_id=tenant.id,
            after_snapshot={
                "code": tenant.code,
                "tenant_type": tenant.tenant_type,
                "path": tenant.path,
                "db_shard_key": tenant.db_shard_key,
                "feature_flags": tenant.feature_flags,
            },
        )
        return tenant

    async def get_tenant(self, session: AsyncSession, tenant_id: str) -> Tenant:
        result = await session.execute(select(Tenant).where(Tenant.id == tenant_id))
        tenant = result.scalar_one_or_none()
        if tenant is None:
            raise NotFoundError(f"Tenant '{tenant_id}' not found.")
        return tenant

    async def list_tenants(
        self,
        session: AsyncSession,
        *,
        root_tenant_id: str | None = None,
    ) -> list[Tenant]:
        """List all tenants (optionally filtered by root_tenant_id) ordered as a hierarchy."""
        stmt = select(Tenant)
        if root_tenant_id:
            stmt = stmt.where(Tenant.root_tenant_id == root_tenant_id)
        stmt = stmt.order_by(Tenant.depth.asc(), Tenant.path.asc())
        result = await session.execute(stmt)
        return list(result.scalars().all())

    async def get_tenant_by_code(self, session: AsyncSession, code: str) -> Tenant:
        result = await session.execute(select(Tenant).where(Tenant.code == code))
        tenant = result.scalar_one_or_none()
        if tenant is None:
            raise NotFoundError(f"Tenant code '{code}' not found.")
        return tenant

    async def list_descendants(
        self,
        session: AsyncSession,
        tenant_id: str,
        *,
        include_self: bool = True,
        active_only: bool = True,
        require_drilldown_enabled: bool = False,
    ) -> list[Tenant]:
        """List all descendant tenants under tenant_id within the same root_tenant_id."""
        anchor = await self.get_tenant(session, tenant_id)
        stmt = select(Tenant).where(Tenant.root_tenant_id == anchor.root_tenant_id)
        if active_only:
            stmt = stmt.where(Tenant.status == TenantStatus.ACTIVE.value)
        result = await session.execute(stmt.order_by(Tenant.depth.asc(), Tenant.path.asc()))
        all_in_group = list(result.scalars().all())

        descendants: list[Tenant] = []
        for candidate in all_in_group:
            if not is_path_within(candidate.path, anchor.path):
                continue
            if not include_self and candidate.id == anchor.id:
                continue
            if (
                require_drilldown_enabled
                and candidate.id != anchor.id
                and not candidate.allow_group_drilldown
            ):
                continue
            descendants.append(candidate)
        return descendants

    async def verify_subtree_drilldown(
        self,
        session: AsyncSession,
        *,
        actor_root_tenant_id: str,
        actor_scope_path: str,
        target_tenant_id: str,
    ) -> tuple[bool, str, Tenant]:
        """Verify that target_tenant lies within actor's subtree and shares root_tenant_id."""
        target = await self.get_tenant(session, target_tenant_id)
        if target.status != TenantStatus.ACTIVE.value:
            return False, f"Target tenant '{target.code}' is not active.", target
        if target.root_tenant_id != actor_root_tenant_id:
            return (
                False,
                "Cross-group drill-down denied: target belongs to a different root_tenant_id.",
                target,
            )
        if not is_path_within(target.path, actor_scope_path):
            return (
                False,
                f"Target path '{target.path}' is outside actor scope '{actor_scope_path}'.",
                target,
            )
        if target.path != actor_scope_path and not target.allow_group_drilldown:
            return (
                False,
                f"Target tenant '{target.code}' has disabled group drill-down.",
                target,
            )
        return True, "Subtree drill-down permitted.", target

    async def assert_subtree_drilldown(
        self,
        session: AsyncSession,
        *,
        actor_root_tenant_id: str,
        actor_scope_path: str,
        target_tenant_id: str,
    ) -> Tenant:
        """Enforce subtree drill-down check or raise CrossTenantAccessError (HTTP 403)."""
        allowed, reason, target = await self.verify_subtree_drilldown(
            session,
            actor_root_tenant_id=actor_root_tenant_id,
            actor_scope_path=actor_scope_path,
            target_tenant_id=target_tenant_id,
        )
        if not allowed:
            raise CrossTenantAccessError(reason)
        return target

    async def update_feature_flags(
        self,
        session: AsyncSession,
        tenant_id: str,
        payload: TenantFeatureFlagsUpdate,
        *,
        actor_id: str = "system",
    ) -> Tenant:
        """Update SaaS package feature flags and bump perm_version for affected users."""
        tenant = await self.get_tenant(session, tenant_id)
        before_flags = list(tenant.feature_flags or [])
        new_flags = normalize_feature_flags(payload.feature_flags)
        tenant.feature_flags = new_flags

        affected_tenant_ids = [tenant.id]
        if payload.propagate_to_descendants:
            descendants = await self.list_descendants(
                session, tenant.id, include_self=False, active_only=False
            )
            for child in descendants:
                child.feature_flags = list(new_flags)
                affected_tenant_ids.append(child.id)

        await session.flush()

        # Bump perm_version for users under affected tenants so cached snapshots refresh immediately.
        user_ids_res = await session.execute(
            select(User.id).where(User.tenant_id.in_(affected_tenant_ids))
        )
        user_ids = list(user_ids_res.scalars().all())
        if user_ids:
            await session.execute(
                update(UserPermVersion)
                .where(
                    UserPermVersion.user_id.in_(user_ids),
                    UserPermVersion.root_tenant_id == tenant.root_tenant_id,
                )
                .values(perm_version=UserPermVersion.perm_version + 1)
            )

        await self.audit.append_log(
            session,
            tenant_id=tenant.id,
            root_tenant_id=tenant.root_tenant_id,
            actor_id=actor_id,
            action="tenant.feature_flags.update",
            resource_type="tenant",
            resource_id=tenant.id,
            before_snapshot={"feature_flags": before_flags},
            after_snapshot={
                "feature_flags": new_flags,
                "propagated_count": len(affected_tenant_ids) - 1,
            },
        )
        return tenant

    async def push_role_template(
        self,
        session: AsyncSession,
        group_tenant_id: str,
        payload: RoleTemplatePushRequest,
        *,
        actor_id: str = "system",
    ) -> list[Role]:
        """Push a Group-level role template down to descendant subsidiaries/plants."""
        group_tenant = await self.get_tenant(session, group_tenant_id)

        role_res = await session.execute(
            select(Role).where(
                Role.id == payload.template_role_id,
                Role.tenant_id == group_tenant.id,
            )
        )
        template_role = role_res.scalar_one_or_none()
        if template_role is None:
            raise NotFoundError(
                f"Role template '{payload.template_role_id}' not found in tenant '{group_tenant_id}'."
            )
        if not template_role.is_template:
            raise ValidationError(f"Role '{template_role.code}' is not marked as a template.")

        # Load template permissions and data scopes
        rp_res = await session.execute(
            select(RolePermission).where(RolePermission.role_id == template_role.id)
        )
        template_perm_ids = [rp.permission_id for rp in rp_res.scalars().all()]

        ds_res = await session.execute(
            select(RoleDataScope).where(RoleDataScope.role_id == template_role.id)
        )
        template_scopes = list(ds_res.scalars().all())

        # Determine target descendant tenants
        if payload.target_tenant_ids:
            targets: list[Tenant] = []
            for tid in payload.target_tenant_ids:
                target = await self.assert_subtree_drilldown(
                    session,
                    actor_root_tenant_id=group_tenant.root_tenant_id,
                    actor_scope_path=group_tenant.path,
                    target_tenant_id=tid,
                )
                if target.id != group_tenant.id:
                    targets.append(target)
        else:
            targets = await self.list_descendants(
                session, group_tenant.id, include_self=False, active_only=True
            )

        pushed_roles: list[Role] = []
        for target in targets:
            existing_res = await session.execute(
                select(Role).where(Role.tenant_id == target.id, Role.code == template_role.code)
            )
            existing_role = existing_res.scalar_one_or_none()

            if existing_role is not None and not payload.overwrite_existing:
                continue

            if existing_role is None:
                child_role = Role(
                    tenant_id=target.id,
                    root_tenant_id=target.root_tenant_id,
                    code=template_role.code,
                    name=template_role.name,
                    is_template=False,
                    source_template_id=template_role.id,
                    field_mask_policy=dict(template_role.field_mask_policy or {}),
                    is_system=template_role.is_system,
                    description=template_role.description,
                )
                session.add(child_role)
                await session.flush()
            else:
                child_role = existing_role
                child_role.name = template_role.name
                child_role.source_template_id = template_role.id
                child_role.field_mask_policy = dict(template_role.field_mask_policy or {})
                child_role.description = template_role.description
                # Clear existing perms & scopes before syncing
                old_rps = await session.execute(
                    select(RolePermission).where(RolePermission.role_id == child_role.id)
                )
                for old_rp in old_rps.scalars().all():
                    await session.delete(old_rp)
                old_ds = await session.execute(
                    select(RoleDataScope).where(RoleDataScope.role_id == child_role.id)
                )
                for old_scope in old_ds.scalars().all():
                    await session.delete(old_scope)
                await session.flush()

            for perm_id in template_perm_ids:
                session.add(RolePermission(role_id=child_role.id, permission_id=perm_id))
            for scope in template_scopes:
                session.add(
                    RoleDataScope(
                        role_id=child_role.id,
                        module_key=scope.module_key,
                        scope_type=scope.scope_type,
                        custom_tenant_ids=list(scope.custom_tenant_ids or []),
                        custom_dept_ids=list(scope.custom_dept_ids or []),
                        custom_site_ids=list(scope.custom_site_ids or []),
                        abac_expr=dict(scope.abac_expr) if scope.abac_expr else None,
                    )
                )
            await session.flush()
            pushed_roles.append(child_role)

        await self.audit.append_log(
            session,
            tenant_id=group_tenant.id,
            root_tenant_id=group_tenant.root_tenant_id,
            actor_id=actor_id,
            action="tenant.role_template.push",
            resource_type="role",
            resource_id=template_role.id,
            is_cross_tenant=bool(pushed_roles),
            after_snapshot={
                "template_code": template_role.code,
                "pushed_tenant_ids": [r.tenant_id for r in pushed_roles],
            },
        )
        return pushed_roles

    # ---- Direct Tenant -> Menu Ceiling Allocation ----

    async def get_tenant_menu_ids(self, session: AsyncSession, tenant_id: str) -> list[str]:
        """Return explicitly allocated menu IDs for a tenant."""
        await self.get_tenant(session, tenant_id)
        res = await session.execute(
            select(TenantMenu.menu_id).where(TenantMenu.tenant_id == tenant_id)
        )
        return sorted(res.scalars().all())

    async def get_effective_tenant_menu_ids(
        self,
        session: AsyncSession,
        tenant: Tenant,
    ) -> set[str] | None:
        """Compute effective menu ceiling by intersecting explicit TenantMenu sets down the ancestor chain.

        Returns None when neither `tenant` nor any ancestor has explicit TenantMenu rows.
        """
        chain_ids: list[str] = []
        current_id: str | None = tenant.id
        visited: set[str] = set()
        while current_id and current_id not in visited:
            visited.add(current_id)
            chain_ids.append(current_id)
            parent_id = (
                await session.execute(
                    select(Tenant.parent_id).where(Tenant.id == current_id)
                )
            ).scalar_one_or_none()
            current_id = parent_id

        res = await session.execute(
            select(TenantMenu.tenant_id, TenantMenu.menu_id).where(
                TenantMenu.tenant_id.in_(chain_ids)
            )
        )
        by_tenant: dict[str, set[str]] = {}
        for tid, mid in res.all():
            by_tenant.setdefault(tid, set()).add(mid)

        if not by_tenant:
            return None

        effective: set[str] | None = None
        for tid in reversed(chain_ids):
            explicit = by_tenant.get(tid)
            if explicit is not None:
                effective = set(explicit) if effective is None else (effective & explicit)
        return effective

    async def get_menu_counts_for_tenants(
        self,
        session: AsyncSession,
        tenant_ids: list[str],
    ) -> dict[str, int]:
        """Batch-count explicitly allocated menu items per tenant."""
        if not tenant_ids:
            return {}
        res = await session.execute(
            select(TenantMenu.tenant_id, func.count(TenantMenu.menu_id))
            .where(TenantMenu.tenant_id.in_(tenant_ids))
            .group_by(TenantMenu.tenant_id)
        )
        return {tid: int(cnt) for tid, cnt in res.all()}

    @staticmethod
    def _derive_feature_flags_from_menus(menus: list[Menu]) -> list[str]:
        """Derive backward-compatible SaaS feature_flags from selected menus."""
        flags: set[str] = set()
        for m in menus:
            rkey = (m.route_key or "").lower()
            pcode = (m.perm_code or "").lower()
            if rkey == "hazards" or pcode.startswith("ehs:hazard:"):
                flags.add("hazard")
            if rkey == "hitl" or pcode.startswith("mcp:hazard:"):
                flags.add("ai_copilot")
                flags.add("hazard")
            if rkey in ("tenants", "dashboard", "org") or pcode.startswith("ehs:inspection:"):
                flags.add("inspection")
        return sorted(flags)

    async def set_tenant_menus(
        self,
        session: AsyncSession,
        tenant_id: str,
        menu_ids: list[str],
        *,
        actor_id: str = "system",
    ) -> list[str]:
        """Replace a tenant's allowed menu ceiling and auto-derive compatible feature_flags."""
        tenant = await self.get_tenant(session, tenant_id)
        cleaned = list(dict.fromkeys(mid for mid in menu_ids if mid))

        selected_menus: list[Menu] = []
        if cleaned:
            m_res = await session.execute(select(Menu).where(Menu.id.in_(cleaned)))
            by_id = {m.id: m for m in m_res.scalars().all()}
            missing = [mid for mid in cleaned if mid not in by_id]
            if missing:
                raise ValidationError(f"Unknown menu_ids: {missing}")
            selected_menus = [by_id[mid] for mid in cleaned]

        old_rows = list(
            (
                await session.execute(
                    select(TenantMenu).where(TenantMenu.tenant_id == tenant.id)
                )
            )
            .scalars()
            .all()
        )
        for row in old_rows:
            await session.delete(row)
        await session.flush()

        for mid in cleaned:
            session.add(TenantMenu(tenant_id=tenant.id, menu_id=mid))

        # Auto-derive backward-compatible feature_flags from selected menus
        derived_flags = self._derive_feature_flags_from_menus(selected_menus)
        tenant.feature_flags = derived_flags
        await session.flush()

        # Bump perm_version for users in this tenant so downstream caches refresh
        user_ids_res = await session.execute(
            select(User.id).where(User.tenant_id == tenant.id)
        )
        user_ids = list(user_ids_res.scalars().all())
        if user_ids:
            await session.execute(
                update(UserPermVersion)
                .where(
                    UserPermVersion.user_id.in_(user_ids),
                    UserPermVersion.root_tenant_id == tenant.root_tenant_id,
                )
                .values(perm_version=UserPermVersion.perm_version + 1)
            )

        await self.audit.append_log(
            session,
            tenant_id=tenant.id,
            root_tenant_id=tenant.root_tenant_id,
            actor_id=actor_id,
            action="tenant.menus.update",
            resource_type="tenant",
            resource_id=tenant.id,
            after_snapshot={
                "menu_count": len(cleaned),
                "derived_feature_flags": derived_flags,
            },
        )
        return cleaned
