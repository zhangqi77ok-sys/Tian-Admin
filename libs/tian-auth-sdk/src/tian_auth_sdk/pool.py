"""统一连接池参数组件：所有服务的异步引擎共用一份口径。

部署拓扑是「应用进程池 → PgBouncer 事务池（每库 default_pool_size=40）
→ PostgreSQL」。应用侧单进程上限取 20（pool_size=10 + max_overflow=10），
两个副本恰好填满每库的服务端池，不多不少：上限超过服务端池时，
多出的连接只会在 PgBouncer 里排队直到超时，吞吐不增、延迟尾巴变长；
上限太小则单进程并发被连接数卡住。pool_timeout 取 10 秒快速失败，
把过载暴露为明确错误而不是 30 秒排队雪崩；pool_recycle 回收长连接，
避免 PgBouncer/网络中间层静默断开后拿到死连接；pre_ping 兜底校验。

环境变量 DB_POOL_SIZE / DB_POOL_MAX_OVERFLOW / DB_POOL_TIMEOUT /
DB_POOL_RECYCLE 可覆盖默认值（扩副本时按「副本数 × 单进程上限 ≤
PgBouncer 每库池」同步调整）；非法值启动期直接拒绝，不静默回退。
"""

from __future__ import annotations

import os

# 单进程默认上限 20，与 PgBouncer 每库 default_pool_size=40 对齐（两副本）。
DEFAULT_POOL_SIZE = 10
DEFAULT_MAX_OVERFLOW = 10
DEFAULT_POOL_TIMEOUT = 10
DEFAULT_POOL_RECYCLE = 1800

# 校验边界：防止误配把连接数放大到打爆 PostgreSQL，或小到不可用。
_BOUNDS = {
    "DB_POOL_SIZE": (1, 100),
    "DB_POOL_MAX_OVERFLOW": (0, 100),
    "DB_POOL_TIMEOUT": (1, 120),
    "DB_POOL_RECYCLE": (60, 86400),
}


def _env_int(name: str, default: int) -> int:
    """读整数环境变量；缺失用默认值，非法或越界启动期拒绝。"""
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = int(raw)
    except ValueError:
        raise ValueError(f"{name} 必须是整数，当前值 {raw!r}") from None
    low, high = _BOUNDS[name]
    if not low <= value <= high:
        raise ValueError(f"{name} 必须在 {low}..{high} 之间，当前值 {value}")
    return value


def pool_kwargs(database_url: str) -> dict[str, object]:
    """返回 create_async_engine 的连接池参数；SQLite 返回空 dict。

    SQLite（本地开发/测试）不接受 QueuePool 参数，由调用方按需
    设置 StaticPool 等；其余（PostgreSQL/asyncpg）统一走本口径。
    """
    if database_url.startswith("sqlite"):
        return {}
    return {
        "pool_size": _env_int("DB_POOL_SIZE", DEFAULT_POOL_SIZE),
        "max_overflow": _env_int("DB_POOL_MAX_OVERFLOW", DEFAULT_MAX_OVERFLOW),
        "pool_timeout": _env_int("DB_POOL_TIMEOUT", DEFAULT_POOL_TIMEOUT),
        "pool_recycle": _env_int("DB_POOL_RECYCLE", DEFAULT_POOL_RECYCLE),
        "pool_pre_ping": True,
    }
