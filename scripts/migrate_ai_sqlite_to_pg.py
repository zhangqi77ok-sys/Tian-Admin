"""把存量 AI SQLite 数据幂等迁移到 PostgreSQL tian_ai_db。

背景：ai-service 事件账本/会话/渠道/专家/eval 曾落本地 SQLite
（AI_DB_PATH），现已统一迁 PostgreSQL（AI_DATABASE_URL）。已有
部署升级前先停 ai-service，再运行本脚本把旧库数据导入 PG：

    AI_DATABASE_URL=postgresql+asyncpg://tian_app:***@pgbouncer:5432/tian_ai_db \
        python scripts/migrate_ai_sqlite_to_pg.py --sqlite /app/data/ai/harness.db

幂等：会话/渠道/专家/eval 按主键 upsert，账本事件按
(session_id, root_tenant_id, seq) 冲突跳过，可重复运行。
回滚：迁移不修改也不删除 SQLite 文件；验证 PG 数据无误前保留
旧文件与 ai_data 卷，如需回滚把 AI_DATABASE_URL 换回 AI_DB_PATH
指向旧文件即可（回滚期间 PG 新增数据不会自动回写 SQLite）。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sqlite3
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

# 允许在仓库根目录直接运行（workspace 包未安装时按源码路径导入）
for _src in (
    "services/ai-service/src",
    "libs/tian-auth-sdk/src",
    "libs/tian-contracts/src",
    "libs/tian-kernel/src",
):
    _path = Path(__file__).resolve().parent.parent / _src
    if _path.is_dir() and str(_path) not in sys.path:
        sys.path.insert(0, str(_path))


def _rows(conn: sqlite3.Connection, table: str) -> list[dict[str, Any]]:
    """读一张旧表全部行；表不存在（旧版本未建）返回空。"""
    exists = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone()
    if not exists:
        return []
    conn.row_factory = sqlite3.Row
    return [dict(r) for r in conn.execute(f"SELECT * FROM {table}")]  # noqa: S608 表名固定


async def migrate(sqlite_path: str, database_url: str) -> dict[str, int]:
    """执行迁移并返回各表导入计数。"""
    from ai_service.adapters.pg_store import PostgresSessionLedger
    from tian_auth_sdk.rls import system_bypass_scope

    conn = sqlite3.connect(f"file:{sqlite_path}?mode=ro", uri=True)
    try:
        sessions = _rows(conn, "ai_sessions")
        providers = _rows(conn, "ai_providers")
        eval_cases = _rows(conn, "ai_eval_cases")
        eval_runs = _rows(conn, "ai_eval_runs")
        agents = _rows(conn, "ai_agents")
        events = _rows(conn, "ledger_events")
    finally:
        conn.close()

    store = PostgresSessionLedger(database_url)
    counts = {"sessions": 0, "providers": 0, "eval_cases": 0, "eval_runs": 0,
              "agents": 0, "ledger_events": 0}
    try:
        await store.init_schema()
        # 跨集团存量数据导入走系统 bypass 作用域
        with system_bypass_scope():
            for row in sessions:
                row["enabled_tools"] = (
                    json.loads(row.pop("enabled_tools_json"))
                    if row.get("enabled_tools_json") is not None
                    else None
                )
                await store.save_session(row)
                counts["sessions"] += 1
            for row in providers:
                await store.save_provider(row)
                counts["providers"] += 1
            for row in eval_cases:
                await store.save_eval_case(json.loads(row["payload_json"]))
                counts["eval_cases"] += 1
            for row in eval_runs:
                await store.save_eval_run(json.loads(row["payload_json"]))
                counts["eval_runs"] += 1
            for row in agents:
                await store.save_agent(json.loads(row["payload_json"]))
                counts["agents"] += 1
            for row in events:
                imported = await store.import_ledger_event(
                    {
                        "session_id": row["session_id"],
                        "seq": int(row["seq"]),
                        "root_tenant_id": row["root_tenant_id"],
                        "event_type": row["event_type"],
                        "payload_json": row["payload_json"],
                        "trace_id": row["trace_id"],
                        "agent_id": row.get("agent_id") or "",
                        "agent_version": row.get("agent_version") or "",
                        "tokens": int(row.get("tokens") or 0),
                        "created_at": datetime.fromisoformat(row["created_at"]),
                    }
                )
                counts["ledger_events"] += int(imported)
    finally:
        await store.dispose()
    return counts


def main() -> None:
    parser = argparse.ArgumentParser(description="AI SQLite 存量数据迁移到 PostgreSQL")
    parser.add_argument("--sqlite", required=True, help="旧 SQLite 文件路径（只读打开）")
    parser.add_argument(
        "--database-url",
        default=os.getenv("AI_DATABASE_URL", ""),
        help="目标 PostgreSQL 连接串，默认读 AI_DATABASE_URL",
    )
    args = parser.parse_args()
    if not args.database_url:
        parser.error("缺少目标库连接串：设置 AI_DATABASE_URL 或 --database-url")
    counts = asyncio.run(migrate(args.sqlite, args.database_url))
    print("迁移完成（幂等，可重复运行）:", counts)


if __name__ == "__main__":
    main()
