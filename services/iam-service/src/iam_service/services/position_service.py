"""Organizational Position / Post Management Service."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from iam_service.exceptions import ConflictError, NotFoundError, ValidationError
from iam_service.models.system import Position, UserPosition
from iam_service.schemas.system import PositionCreate, PositionUpdate
from iam_service.services.org_service import OrgService
from iam_service.services.tenant_service import TenantService


class PositionService:
    """Manages tenant-scoped job positions and User <-> Position assignments."""

    def __init__(self, tenant_service: TenantService, org_service: OrgService) -> None:
        self.tenants = tenant_service
        self.org = org_service

    async def list_positions(
        self,
        session: AsyncSession,
        *,
        tenant_id: str | None = None,
        root_tenant_id: str | None = None,
        status: str | None = None,
    ) -> list[Position]:
        stmt = select(Position)
        if tenant_id:
            stmt = stmt.where(Position.tenant_id == tenant_id)
        if root_tenant_id:
            stmt = stmt.where(Position.root_tenant_id == root_tenant_id)
        if status:
            stmt = stmt.where(Position.status == status)
        stmt = stmt.order_by(Position.sort_order.asc(), Position.created_at.asc())
        return list((await session.execute(stmt)).scalars().all())

    async def get_position(self, session: AsyncSession, position_id: str) -> Position:
        pos = (
            await session.execute(select(Position).where(Position.id == position_id))
        ).scalar_one_or_none()
        if pos is None:
            raise NotFoundError(f"Position '{position_id}' not found.")
        return pos

    async def create_position(
        self,
        session: AsyncSession,
        payload: PositionCreate,
    ) -> Position:
        tenant = await self.tenants.get_tenant(session, payload.tenant_id)
        dup = (
            await session.execute(
                select(Position).where(
                    Position.tenant_id == tenant.id, Position.code == payload.code.strip()
                )
            )
        ).scalar_one_or_none()
        if dup is not None:
            raise ConflictError(
                f"Position code '{payload.code}' already exists in tenant '{tenant.code}'."
            )

        pos = Position(
            tenant_id=tenant.id,
            root_tenant_id=tenant.root_tenant_id,
            code=payload.code.strip(),
            name=payload.name.strip(),
            sort_order=payload.sort_order,
            status=payload.status,
            remark=payload.remark,
        )
        session.add(pos)
        await session.flush()
        return pos

    async def update_position(
        self,
        session: AsyncSession,
        position_id: str,
        payload: PositionUpdate,
    ) -> Position:
        pos = await self.get_position(session, position_id)
        if payload.name is not None:
            pos.name = payload.name.strip()
        if payload.sort_order is not None:
            pos.sort_order = payload.sort_order
        if payload.status is not None:
            pos.status = payload.status
        if payload.remark is not None:
            pos.remark = payload.remark
        await session.flush()
        return pos

    async def delete_position(self, session: AsyncSession, position_id: str) -> None:
        pos = await self.get_position(session, position_id)
        # Explicit child cleanup (safe even on SQLite without PRAGMA foreign_keys=ON)
        bindings = list(
            (
                await session.execute(
                    select(UserPosition).where(UserPosition.position_id == pos.id)
                )
            )
            .scalars()
            .all()
        )
        for row in bindings:
            await session.delete(row)
        await session.flush()
        await session.delete(pos)
        await session.flush()

    async def set_user_positions(
        self,
        session: AsyncSession,
        user_id: str,
        position_ids: list[str],
    ) -> tuple[list[str], list[str]]:
        """Replace a user's assigned positions and return `(position_ids, position_names)`."""
        user = await self.org.get_user(session, user_id)
        cleaned_ids = list(dict.fromkeys(pid for pid in position_ids if pid))

        positions: list[Position] = []
        if cleaned_ids:
            res = await session.execute(
                select(Position).where(Position.id.in_(cleaned_ids))
            )
            by_id = {p.id: p for p in res.scalars().all()}
            missing = [pid for pid in cleaned_ids if pid not in by_id]
            if missing:
                raise ValidationError(f"Unknown position_ids: {missing}")
            for pid in cleaned_ids:
                pos = by_id[pid]
                if not user.is_super_admin and pos.root_tenant_id != user.root_tenant_id:
                    raise ValidationError(
                        f"Position '{pos.code}' belongs to a different root_tenant_id."
                    )
                positions.append(pos)

        existing = list(
            (
                await session.execute(
                    select(UserPosition).where(UserPosition.user_id == user.id)
                )
            )
            .scalars()
            .all()
        )
        for row in existing:
            await session.delete(row)
        await session.flush()

        for pos in positions:
            session.add(UserPosition(user_id=user.id, position_id=pos.id))
        await session.flush()

        return [p.id for p in positions], [p.name for p in positions]

    async def get_positions_for_users(
        self,
        session: AsyncSession,
        user_ids: list[str],
    ) -> dict[str, tuple[list[str], list[str]]]:
        """Batch-load `(position_ids, position_names)` keyed by `user_id`."""
        if not user_ids:
            return {}
        res = await session.execute(
            select(UserPosition.user_id, Position.id, Position.name)
            .join(Position, Position.id == UserPosition.position_id)
            .where(UserPosition.user_id.in_(user_ids))
            .order_by(Position.sort_order.asc(), Position.name.asc())
        )
        out: dict[str, tuple[list[str], list[str]]] = {}
        for uid, pid, pname in res.all():
            ids_list, names_list = out.setdefault(uid, ([], []))
            ids_list.append(pid)
            names_list.append(pname)
        return out
