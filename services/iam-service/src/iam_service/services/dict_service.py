"""字典类型/字典项管理与后端标签自动翻译服务。"""

from __future__ import annotations

import asyncio
import copy
import time
from collections.abc import Callable
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from iam_service.exceptions import ConflictError, NotFoundError, ValidationError
from iam_service.models.system import DictItem, DictType
from iam_service.schemas.system import (
    DictItemCreate,
    DictItemOut,
    DictItemUpdate,
    DictTranslateItemOut,
    DictTranslateRequest,
    DictTranslateResponse,
    DictTypeCreate,
    DictTypeUpdate,
)
from iam_service.security import sanitize_path_label

DEFAULT_FALLBACK_LABELS: dict[str, dict[str, str]] = {
    "tenant_type": {
        "GROUP": "集团总部",
        "SUBSIDIARY": "子公司",
        "PLANT": "工厂/基地",
    },
    "isolation_mode": {
        "SHARED_ROW": "共享行级隔离",
        "DEDICATED_SCHEMA": "独立 Schema",
        "DEDICATED_DB": "独享数据库",
    },
    "data_scope": {
        "SELF": "仅本人",
        "SELF_AND_PARTICIPANT": "本人及参与",
        "DEPT": "本部门",
        "DEPT_SUBTREE": "本部门及下属",
        "SITE_GRID": "属地安全网格",
        "TENANT": "本租户",
        "TENANT_SUBTREE": "本租户及下属",
        "CUSTOM": "自定义范围",
    },
    "user_type": {
        "INTERNAL": "内部员工",
        "CONTRACTOR": "外部承包商",
        "SERVICE": "服务账号",
    },
    "status": {
        "ACTIVE": "正常",
        "DISABLED": "停用",
        "OFFBOARDED": "已离职",
        "LOCKED": "已锁定",
        "SUSPENDED": "已挂起",
        "REVOKED": "已撤销",
        "EXPIRED": "已过期",
    },
    "actor_type": {
        "HUMAN": "人工用户",
        "AI_AGENT": "AI 智能体",
        "IOT": "物联网设备",
        "SYSTEM": "系统任务",
    },
    "audit_action": {
        "auth.login": "用户登录",
        "auth.tenant.switch": "切换租户视角",
        "auth.kick_out": "强制下线",
        "auth.mfa.enroll": "绑定 MFA",
        "auth.oidc.login": "OIDC 单点登录",
        "auth.api_key.create": "创建 API 密钥",
        "auth.api_key.revoke": "吊销 API 密钥",
        "tenant.create": "创建租户",
        "tenant.feature_flags.update": "更新套餐功能",
        "tenant.role_template.push": "下发角色模板",
        "org.department.create": "创建部门",
        "org.site_grid.create": "创建安全网格",
        "org.user.create": "创建用户",
        "org.user.certs.update": "更新安全资质",
        "rbac.role.create": "创建角色",
        "governance.role.assign": "分配角色",
        "governance.sod_rule.create": "创建互斥规则",
        "governance.delegation.create": "创建临时代理",
        "governance.delegation.revoke": "撤销临时代理",
        "governance.user.offboard": "一键离职",
    },
}


class DictService:
    """字典类型、平铺/树形字典项管理与后端标签翻译。

    翻译映射是全局只读标签数据（不含租户维度），被几乎每个列表
    端点调用，故做进程内缓存：TTL 内只查一次库，冷启动/过期时
    单飞加载防击穿，本进程内任何字典写操作立即失效；跨进程
    变更的陈旧窗口由 TTL 界定。返回值深拷贝，调用方篡改不
    污染缓存。
    """

    def __init__(
        self,
        *,
        cache_ttl_seconds: float = 30.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._cache_ttl_seconds = cache_ttl_seconds
        self._clock = clock
        self._dict_map_cache: dict[str, dict[str, dict[str, Any]]] | None = None
        self._dict_map_cached_at: float = 0.0
        self._dict_map_lock = asyncio.Lock()

    def invalidate_dict_map(self) -> None:
        """字典写操作后立即失效翻译映射缓存，下一次读回源查库。"""
        self._dict_map_cache = None
        self._dict_map_cached_at = 0.0

    # ---- DictType CRUD ----

    async def list_types(
        self,
        session: AsyncSession,
        *,
        code: str | None = None,
        name: str | None = None,
        status: str | None = None,
    ) -> list[DictType]:
        stmt = select(DictType)
        if code:
            stmt = stmt.where(DictType.code.ilike(f"%{code.strip()}%"))
        if name:
            stmt = stmt.where(DictType.name.ilike(f"%{name.strip()}%"))
        if status:
            stmt = stmt.where(DictType.status == status)
        stmt = stmt.order_by(DictType.created_at.asc(), DictType.code.asc())
        return list((await session.execute(stmt)).scalars().all())

    async def get_type(self, session: AsyncSession, type_id: str) -> DictType:
        dt = (
            await session.execute(select(DictType).where(DictType.id == type_id))
        ).scalar_one_or_none()
        if dt is None:
            raise NotFoundError(f"Dictionary type '{type_id}' not found.")
        return dt

    async def get_type_by_code(self, session: AsyncSession, code: str) -> DictType:
        dt = (
            await session.execute(select(DictType).where(DictType.code == code))
        ).scalar_one_or_none()
        if dt is None:
            raise NotFoundError(f"Dictionary type code '{code}' not found.")
        return dt

    async def create_type(
        self,
        session: AsyncSession,
        payload: DictTypeCreate,
    ) -> DictType:
        existing = (
            await session.execute(select(DictType).where(DictType.code == payload.code))
        ).scalar_one_or_none()
        if existing is not None:
            raise ConflictError(f"Dictionary type code '{payload.code}' already exists.")
        dt = DictType(
            code=payload.code.strip(),
            name=payload.name.strip(),
            is_tree=payload.is_tree,
            status=payload.status,
            remark=payload.remark,
        )
        session.add(dt)
        await session.flush()
        self.invalidate_dict_map()
        return dt

    async def update_type(
        self,
        session: AsyncSession,
        type_id: str,
        payload: DictTypeUpdate,
    ) -> DictType:
        dt = await self.get_type(session, type_id)
        if payload.name is not None:
            dt.name = payload.name.strip()
        if payload.is_tree is not None:
            dt.is_tree = payload.is_tree
        if payload.status is not None:
            dt.status = payload.status
        if payload.remark is not None:
            dt.remark = payload.remark
        await session.flush()
        self.invalidate_dict_map()
        return dt

    async def delete_type(self, session: AsyncSession, type_id: str) -> None:
        dt = await self.get_type(session, type_id)
        await session.delete(dt)
        await session.flush()
        self.invalidate_dict_map()

    # ---- DictItem CRUD & Tree Builder ----

    async def _compute_item_path(
        self,
        session: AsyncSession,
        *,
        dict_type_code: str,
        value: str,
        parent_id: str | None,
    ) -> str:
        seg = sanitize_path_label(value)
        if not parent_id:
            return seg
        parent = (
            await session.execute(select(DictItem).where(DictItem.id == parent_id))
        ).scalar_one_or_none()
        if parent is None:
            raise NotFoundError(f"Parent dict item '{parent_id}' not found.")
        if parent.dict_type_code != dict_type_code:
            raise ValidationError("Parent dict item must belong to the same dict_type_code.")
        return f"{parent.path}.{seg}"

    async def create_item(
        self,
        session: AsyncSession,
        payload: DictItemCreate,
    ) -> DictItem:
        await self.get_type_by_code(session, payload.dict_type_code)
        dup = (
            await session.execute(
                select(DictItem).where(
                    DictItem.dict_type_code == payload.dict_type_code,
                    DictItem.value == payload.value,
                )
            )
        ).scalar_one_or_none()
        if dup is not None:
            raise ConflictError(
                f"Dict item value '{payload.value}' already exists under '{payload.dict_type_code}'."
            )

        path = await self._compute_item_path(
            session,
            dict_type_code=payload.dict_type_code,
            value=payload.value,
            parent_id=payload.parent_id,
        )
        item = DictItem(
            dict_type_code=payload.dict_type_code,
            parent_id=payload.parent_id,
            path=path,
            label=payload.label.strip(),
            value=payload.value.strip(),
            sort_order=payload.sort_order,
            tag_color=payload.tag_color or "default",
            status=payload.status,
            remark=payload.remark,
        )
        session.add(item)
        await session.flush()
        self.invalidate_dict_map()
        return item

    async def update_item(
        self,
        session: AsyncSession,
        item_id: str,
        payload: DictItemUpdate,
    ) -> DictItem:
        item = (
            await session.execute(select(DictItem).where(DictItem.id == item_id))
        ).scalar_one_or_none()
        if item is None:
            raise NotFoundError(f"Dict item '{item_id}' not found.")

        old_path = item.path
        recompute = False
        if payload.parent_id is not None and payload.parent_id != item.parent_id:
            if payload.parent_id == item.id:
                raise ValidationError("Dict item cannot be its own parent.")
            item.parent_id = payload.parent_id or None
            recompute = True
        if payload.value is not None and payload.value.strip() != item.value:
            item.value = payload.value.strip()
            recompute = True
        if payload.label is not None:
            item.label = payload.label.strip()
        if payload.sort_order is not None:
            item.sort_order = payload.sort_order
        if payload.tag_color is not None:
            item.tag_color = payload.tag_color
        if payload.status is not None:
            item.status = payload.status
        if payload.remark is not None:
            item.remark = payload.remark

        if recompute:
            new_path = await self._compute_item_path(
                session,
                dict_type_code=item.dict_type_code,
                value=item.value,
                parent_id=item.parent_id,
            )
            item.path = new_path
            # Update descendants' materialized paths
            all_items = list(
                (
                    await session.execute(
                        select(DictItem).where(DictItem.dict_type_code == item.dict_type_code)
                    )
                )
                .scalars()
                .all()
            )
            prefix = f"{old_path}."
            for desc_item in all_items:
                if desc_item.id != item.id and desc_item.path.startswith(prefix):
                    desc_item.path = new_path + desc_item.path[len(old_path) :]

        await session.flush()
        self.invalidate_dict_map()
        return item

    async def delete_item(self, session: AsyncSession, item_id: str) -> None:
        item = (
            await session.execute(select(DictItem).where(DictItem.id == item_id))
        ).scalar_one_or_none()
        if item is None:
            raise NotFoundError(f"Dict item '{item_id}' not found.")
        await session.delete(item)
        await session.flush()
        self.invalidate_dict_map()

    async def list_items(
        self,
        session: AsyncSession,
        *,
        type_code: str,
        tree: bool = False,
    ) -> list[DictItemOut]:
        rows = list(
            (
                await session.execute(
                    select(DictItem)
                    .where(DictItem.dict_type_code == type_code)
                    .order_by(DictItem.sort_order.asc(), DictItem.created_at.asc())
                )
            )
            .scalars()
            .all()
        )
        nodes = [DictItemOut.model_validate(r) for r in rows]
        if not tree:
            return nodes

        by_id = {node.id: node for node in nodes}
        roots: list[DictItemOut] = []
        for node in nodes:
            if node.parent_id and node.parent_id in by_id:
                by_id[node.parent_id].children.append(node)
            else:
                roots.append(node)
        return roots

    # ---- Translation Map & Batch Translate ----

    async def get_dict_map(
        self,
        session: AsyncSession,
    ) -> dict[str, dict[str, dict[str, Any]]]:
        """返回全部启用字典项的翻译映射 `{type_code: {value: {...}}}`。

        TTL 内直接返回缓存深拷贝（零查库）；冷启动或过期时单飞
        加载，并发请求只打一次库。会话带未提交变更时绕过缓存
        且不回填，避免把未提交/可能回滚的数据缓存下来。
        """
        if session.new or session.dirty or session.deleted:
            return await self._load_dict_map(session)
        cached = self._fresh_dict_map()
        if cached is not None:
            return copy.deepcopy(cached)
        async with self._dict_map_lock:
            # 等锁期间可能已被其他协程加载完成，二次检查避免重复查库
            cached = self._fresh_dict_map()
            if cached is not None:
                return copy.deepcopy(cached)
            mapping = await self._load_dict_map(session)
            self._dict_map_cache = mapping
            self._dict_map_cached_at = self._clock()
            return copy.deepcopy(mapping)

    def _fresh_dict_map(self) -> dict[str, dict[str, dict[str, Any]]] | None:
        """缓存存在且未过期时返回，否则返回 None。"""
        if self._dict_map_cache is None:
            return None
        if self._clock() - self._dict_map_cached_at >= self._cache_ttl_seconds:
            return None
        return self._dict_map_cache

    async def _load_dict_map(
        self,
        session: AsyncSession,
    ) -> dict[str, dict[str, dict[str, Any]]]:
        """全表扫描启用字典项构建翻译映射（缓存未命中时才走）。"""
        rows = list(
            (
                await session.execute(
                    select(DictItem)
                    .where(DictItem.status == "ACTIVE")
                    .order_by(
                        DictItem.dict_type_code.asc(),
                        DictItem.sort_order.asc(),
                        DictItem.created_at.asc(),
                    )
                )
            )
            .scalars()
            .all()
        )
        mapping: dict[str, dict[str, dict[str, Any]]] = {}
        for row in rows:
            mapping.setdefault(row.dict_type_code, {})[row.value] = {
                "label": row.label,
                "tag_color": row.tag_color,
                "parent_id": row.parent_id,
            }
        return mapping

    def translate_from_map(
        self,
        dict_map: dict[str, dict[str, dict[str, Any]]],
        type_code: str,
        value: str | None,
    ) -> tuple[str, str]:
        """Resolve `(label, tag_color)` from DB dict_map with built-in Chinese fallback."""
        if not value:
            return "", "default"
        val_str = str(value)
        entry = dict_map.get(type_code, {}).get(val_str)
        if entry is not None:
            return str(entry["label"]), str(entry.get("tag_color", "default"))
        fallback = DEFAULT_FALLBACK_LABELS.get(type_code, {}).get(val_str)
        if fallback is not None:
            return fallback, "default"
        return val_str, "default"

    async def translate_batch(
        self,
        session: AsyncSession,
        req: DictTranslateRequest,
    ) -> DictTranslateResponse:
        dict_map = await self.get_dict_map(session)
        translated: list[DictTranslateItemOut] = []
        for item in req.items:
            label, color = self.translate_from_map(dict_map, item.type_code, item.value)
            translated.append(
                DictTranslateItemOut(
                    type_code=item.type_code,
                    value=item.value,
                    label=label,
                    tag_color=color,
                )
            )
        return DictTranslateResponse(items=translated)
