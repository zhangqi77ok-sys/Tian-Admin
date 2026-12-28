"""P1 回归测试：字典翻译映射必须走缓存，不能每请求全表扫描。

get_dict_map 被 25 处列表端点调用，修复前每次都全表扫描
iam_dict_items。修复后：TTL 内只查一次库；字典写操作立即失效；
并发冷启动单飞（只查一次）；调用方改返回值不污染缓存；
TTL 过期后重新查库（界定跨进程陈旧窗口）。
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from iam_service.schemas.system import DictItemCreate, DictTypeCreate
from iam_service.services.dict_service import DictService


class _FakeResult:
    def __init__(self, rows):
        self._rows = rows

    def scalars(self):
        return self

    def all(self):
        return list(self._rows)

    def scalar_one_or_none(self):
        return self._rows[0] if self._rows else None


class _FakeSession:
    """只模拟 get_dict_map 与字典写路径用到的会话行为，并计数查询。"""

    def __init__(self, rows):
        self.rows = rows
        self.execute_count = 0
        self.new = set()
        self.dirty = set()
        self.deleted = set()
        self.added = []

    async def execute(self, _stmt):
        self.execute_count += 1
        # 模拟真实库往返延迟，放大并发冷启动的击穿窗口
        await asyncio.sleep(0.01)
        return _FakeResult(self.rows)

    def add(self, obj):
        self.added.append(obj)

    async def flush(self):
        return None

    async def delete(self, obj):
        self.deleted.add(obj)


def _row(code="status", value="ACTIVE", label="正常"):
    return SimpleNamespace(
        dict_type_code=code, value=value, label=label, tag_color="green", parent_id=None
    )


@pytest.mark.asyncio
async def test_dict_map_cached_within_ttl_and_copy_isolated() -> None:
    svc = DictService()
    session = _FakeSession([_row()])

    first = await svc.get_dict_map(session)  # type: ignore[arg-type]
    second = await svc.get_dict_map(session)  # type: ignore[arg-type]

    assert first["status"]["ACTIVE"]["label"] == "正常"
    assert second == first
    assert session.execute_count == 1, "TTL 内第二次调用不应再查库"

    # 调用方篡改返回值不得污染缓存
    second["status"]["ACTIVE"]["label"] = "被篡改"
    third = await svc.get_dict_map(session)  # type: ignore[arg-type]
    assert third["status"]["ACTIVE"]["label"] == "正常"
    assert session.execute_count == 1


@pytest.mark.asyncio
async def test_dict_map_cold_start_single_flight() -> None:
    svc = DictService()
    session = _FakeSession([_row()])

    results = await asyncio.gather(
        *(svc.get_dict_map(session) for _ in range(20))  # type: ignore[arg-type]
    )

    assert all(r["status"]["ACTIVE"]["label"] == "正常" for r in results)
    assert session.execute_count == 1, "并发冷启动应单飞，只查一次库"


@pytest.mark.asyncio
async def test_dict_write_invalidates_cache() -> None:
    svc = DictService()
    session = _FakeSession([_row()])
    await svc.get_dict_map(session)  # type: ignore[arg-type]
    assert session.execute_count == 1

    # 写字典类型后缓存失效，下一次读必须回源
    write_session = _FakeSession([])
    await svc.create_type(write_session, DictTypeCreate(code="kind", name="类型"))  # type: ignore[arg-type]
    await svc.get_dict_map(session)  # type: ignore[arg-type]
    assert session.execute_count == 2

    # 写字典项同样失效（get_type_by_code 与查重各查一次，走写会话计数）
    item_session = _FakeSession([SimpleNamespace(code="status")])
    # 查重需要返回空：用队列式会话模拟两次 execute 的不同结果
    results = [_FakeResult([SimpleNamespace(code="status")]), _FakeResult([])]

    async def _execute(_stmt):
        return results.pop(0)

    item_session.execute = _execute  # type: ignore[method-assign]
    await svc.create_item(
        item_session,  # type: ignore[arg-type]
        DictItemCreate(dict_type_code="status", label="停用", value="DISABLED"),
    )
    await svc.get_dict_map(session)  # type: ignore[arg-type]
    assert session.execute_count == 3


@pytest.mark.asyncio
async def test_dict_map_ttl_expiry_reloads() -> None:
    now = [1000.0]
    svc = DictService(cache_ttl_seconds=30.0, clock=lambda: now[0])
    session = _FakeSession([_row()])

    await svc.get_dict_map(session)  # type: ignore[arg-type]
    now[0] += 29.0
    await svc.get_dict_map(session)  # type: ignore[arg-type]
    assert session.execute_count == 1

    now[0] += 2.0
    session.rows = [_row(label="已更新")]
    refreshed = await svc.get_dict_map(session)  # type: ignore[arg-type]
    assert refreshed["status"]["ACTIVE"]["label"] == "已更新"
    assert session.execute_count == 2
