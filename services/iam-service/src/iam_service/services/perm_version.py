"""perm_version 批量 bump：快照缓存失效的统一入口。

无版本行的用户默认版本为 1，只 UPDATE 已有行会让他们的版本
永远不变、各处快照缓存的版本校验形同虚设，故缺行时补建为 2。
所有「权限相关变更后 bump」的写路径都应走这里，不要各写一份
UPDATE。
"""

from __future__ import annotations

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from iam_service.models.user import UserPermVersion


async def bump_perm_versions(
    session: AsyncSession,
    user_ids: list[str],
    root_tenant_id: str,
) -> None:
    """批量 bump 用户 perm_version，使各处快照缓存立即失效。"""
    unique_ids = list(dict.fromkeys(user_ids))
    if not unique_ids:
        return
    existing_res = await session.execute(
        select(UserPermVersion.user_id).where(
            UserPermVersion.user_id.in_(unique_ids),
            UserPermVersion.root_tenant_id == root_tenant_id,
        )
    )
    existing = set(existing_res.scalars().all())
    if existing:
        await session.execute(
            update(UserPermVersion)
            .where(
                UserPermVersion.user_id.in_(existing),
                UserPermVersion.root_tenant_id == root_tenant_id,
            )
            .values(perm_version=UserPermVersion.perm_version + 1)
        )
    for uid in unique_ids:
        if uid not in existing:
            session.add(
                UserPermVersion(
                    user_id=uid,
                    root_tenant_id=root_tenant_id,
                    perm_version=2,
                )
            )
    await session.flush()
