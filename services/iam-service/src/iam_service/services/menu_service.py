"""Hierarchical Menu Management and User-Authorized Navigation Tree Service."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from iam_service.exceptions import ForbiddenError, NotFoundError, ValidationError
from iam_service.models.system import Menu, MenuType, RoleMenu, TenantMenu
from iam_service.models.user import UserStatus
from iam_service.schemas.system import MenuCreate, MenuOut, MenuUpdate
from iam_service.security import utc_now
from iam_service.services.audit_service import AuditService
from iam_service.services.org_service import OrgService
from iam_service.services.rbac_compiler import RBACCompilerService
from iam_service.services.tenant_service import TenantService


def _build_menu_tree(nodes: list[MenuOut]) -> list[MenuOut]:
    by_id = {n.id: n for n in nodes}
    roots: list[MenuOut] = []
    for node in nodes:
        if node.parent_id and node.parent_id in by_id:
            by_id[node.parent_id].children.append(node)
        else:
            roots.append(node)
    return roots


class MenuService:
    """Manages hierarchical navigation menus and compiles authorized user menu trees."""

    def __init__(
        self,
        org_service: OrgService,
        tenant_service: TenantService,
        rbac_compiler: RBACCompilerService,
        audit_service: AuditService | None = None,
    ) -> None:
        self.org = org_service
        self.tenants = tenant_service
        self.rbac = rbac_compiler
        self.audit = audit_service

    async def list_menus(
        self,
        session: AsyncSession,
        *,
        tree: bool = True,
    ) -> list[MenuOut]:
        rows = list(
            (
                await session.execute(
                    select(Menu).order_by(Menu.sort_order.asc(), Menu.created_at.asc())
                )
            )
            .scalars()
            .all()
        )
        nodes = [MenuOut.model_validate(r) for r in rows]
        return _build_menu_tree(nodes) if tree else nodes

    async def get_menu(self, session: AsyncSession, menu_id: str) -> Menu:
        menu = (
            await session.execute(select(Menu).where(Menu.id == menu_id))
        ).scalar_one_or_none()
        if menu is None:
            raise NotFoundError(f"Menu '{menu_id}' not found.")
        return menu

    async def create_menu(self, session: AsyncSession, payload: MenuCreate) -> Menu:
        if payload.parent_id:
            await self.get_menu(session, payload.parent_id)
        menu = Menu(
            parent_id=payload.parent_id,
            menu_type=payload.menu_type.value,
            title=payload.title.strip(),
            route_key=payload.route_key,
            route_path=payload.route_path,
            icon=payload.icon,
            perm_code=payload.perm_code or None,
            sort_order=payload.sort_order,
            visible=payload.visible,
            status=payload.status,
        )
        session.add(menu)
        await session.flush()
        return menu

    async def update_menu(
        self,
        session: AsyncSession,
        menu_id: str,
        payload: MenuUpdate,
    ) -> Menu:
        menu = await self.get_menu(session, menu_id)
        if payload.parent_id is not None:
            if payload.parent_id == menu.id:
                raise ValidationError("Menu cannot be its own parent.")
            if payload.parent_id:
                await self.get_menu(session, payload.parent_id)
            menu.parent_id = payload.parent_id or None
        if payload.menu_type is not None:
            menu.menu_type = payload.menu_type.value
        if payload.title is not None:
            menu.title = payload.title.strip()
        if payload.route_key is not None:
            menu.route_key = payload.route_key
        if payload.route_path is not None:
            menu.route_path = payload.route_path
        if payload.icon is not None:
            menu.icon = payload.icon
        if payload.perm_code is not None:
            menu.perm_code = payload.perm_code or None
        if payload.sort_order is not None:
            menu.sort_order = payload.sort_order
        if payload.visible is not None:
            menu.visible = payload.visible
        if payload.status is not None:
            menu.status = payload.status
        await session.flush()
        return menu

    async def delete_menu(self, session: AsyncSession, menu_id: str) -> None:
        menu = await self.get_menu(session, menu_id)
        child = (
            await session.execute(select(Menu.id).where(Menu.parent_id == menu.id).limit(1))
        ).scalar_one_or_none()
        if child is not None:
            raise ValidationError(
                "Cannot delete menu with child menus or buttons.",
                status_code=400,
            )
        for model in (RoleMenu, TenantMenu):
            rows = list(
                (await session.execute(select(model).where(model.menu_id == menu.id)))
                .scalars()
                .all()
            )
            for row in rows:
                await session.delete(row)
        await session.flush()
        await session.delete(menu)
        await session.flush()

    async def get_my_menu_tree(
        self,
        session: AsyncSession,
        *,
        user_id: str,
        effective_tenant_id: str,
        include_buttons: bool = False,
    ) -> list[MenuOut]:
        """Return only visible, active, authorized menus as a nested tree for the caller."""
        user = await self.org.get_user(session, user_id)
        if user.status != UserStatus.ACTIVE.value:
            raise ForbiddenError(
                f"User '{user.username}' is not active (status={user.status}).",
                code="USER_INACTIVE",
            )
        rows = list(
            (
                await session.execute(
                    select(Menu)
                    .where(Menu.visible.is_(True), Menu.status == "ACTIVE")
                    .order_by(Menu.sort_order.asc(), Menu.created_at.asc())
                )
            )
            .scalars()
            .all()
        )
        if not include_buttons:
            rows = [r for r in rows if r.menu_type != MenuType.BUTTON.value]

        if user.is_super_admin:
            return _build_menu_tree([MenuOut.model_validate(r) for r in rows])

        snapshot = await self.rbac.compile_snapshot(session, user_id, effective_tenant_id)
        action_perms = set(snapshot.action_perms)

        # Also check explicit RoleMenu bindings for the user's active roles on effective_tenant
        target_tenant = await self.tenants.get_tenant(session, effective_tenant_id)
        active_pairs = await self.rbac._get_active_user_roles_for_target(
            session, user_id, target_tenant, now=utc_now()
        )
        active_role_ids = [role.id for _, role in active_pairs]
        explicit_menu_ids: set[str] = set()
        if active_role_ids:
            rm_res = await session.execute(
                select(RoleMenu.menu_id).where(RoleMenu.role_id.in_(active_role_ids))
            )
            explicit_menu_ids = set(rm_res.scalars().all())

        # Check effective TenantMenu ceiling (including ancestor inheritance!)
        effective_tenant_menu_ids = await self.tenants.get_effective_tenant_menu_ids(
            session, target_tenant
        )
        tenant_menu_ids = effective_tenant_menu_ids or set()
        enforce_tenant_ceiling = effective_tenant_menu_ids is not None

        full_tree = _build_menu_tree([MenuOut.model_validate(r) for r in rows])

        def _filter_node(node: MenuOut) -> MenuOut | None:
            filtered_children: list[MenuOut] = []
            for child in node.children:
                kept = _filter_node(child)
                if kept is not None:
                    filtered_children.append(kept)

            if node.menu_type == MenuType.DIR.value:
                if not filtered_children:
                    return None
                return node.model_copy(update={"children": filtered_children})

            if enforce_tenant_ceiling and node.id not in tenant_menu_ids:
                return None

            is_allowed = (
                "*" in action_perms
                or not node.perm_code
                or node.perm_code in action_perms
                or node.id in explicit_menu_ids
            )
            if not is_allowed:
                return None
            return node.model_copy(update={"children": filtered_children})

        result: list[MenuOut] = []
        for root in full_tree:
            kept = _filter_node(root)
            if kept is not None:
                result.append(kept)
        return result
