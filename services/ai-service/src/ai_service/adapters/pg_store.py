"""L1 PostgreSQL 持久化适配器（生产唯一口径，消灭数据库双轨）。

事件账本（DSH append-only）、会话、加密模型渠道、专家 Agent 与
评测集/回归历史全部落 PostgreSQL 独立库 tian_ai_db，与 IAM/IoT
同口径：经 PgBouncer 事务池、应用角色（非超级用户）连接、统一
连接池参数、事务级 GUC 注入（attach_pg_rls_listener）。

租户隔离纵深防御两层：
- 应用层查询强制携带 root_tenant_id（与旧 SQLite 适配器一致）；
- 数据库层每表 ENABLE + FORCE RLS，策略只认显式 system_bypass
  或本集团 root GUC，未设 GUC 不放行（fail-closed，与 IAM 迁移
  0008 同口径）。无 root 列的全局表（专家/eval）要求已验证上下文
  （bypass 或集团 GUC 非空），与 IAM 迁移 0009 全局表口径一致；
  模型渠道 root 为空表示全局渠道，任意已验证集团可见。

SQLite 适配器（sqlite_store）只保留本地开发/测试可选，生产
Compose 不再设置 AI_DB_PATH、不再挂 SQLite 数据卷。
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from tian_auth_sdk.pool import pool_kwargs
from tian_auth_sdk.rls import attach_pg_rls_listener, system_bypass_scope

from ai_service.core.contracts import EventType, LedgerEvent

# AI 状态全部表（与旧 SQLite 表名一致，便于存量数据迁移对照）
AI_TABLES = (
    "ledger_events",
    "ai_sessions",
    "ai_providers",
    "ai_eval_cases",
    "ai_eval_runs",
    "ai_agents",
)

_BYPASS = "current_setting('app.system_bypass', true) = 'true'"
_ROOT_GUC = "nullif(current_setting('app.current_root_tenant_id', true), '')"

# 每表 RLS 谓词：USING 与 WITH CHECK 同一份，读写同口径
_RLS_PREDICATES = {
    "ledger_events": f"{_BYPASS} OR root_tenant_id = {_ROOT_GUC}",
    "ai_sessions": f"{_BYPASS} OR root_tenant_id = {_ROOT_GUC}",
    # 全局渠道（root 为空）对任意已验证集团可见，集团渠道只见本集团
    "ai_providers": f"{_BYPASS} OR root_tenant_id IS NULL OR root_tenant_id = {_ROOT_GUC}",
    # 全局表无 root 列：要求已验证上下文（集团 GUC 非空），防无上下文裸读
    "ai_eval_cases": f"{_BYPASS} OR {_ROOT_GUC} IS NOT NULL",
    "ai_eval_runs": f"{_BYPASS} OR {_ROOT_GUC} IS NOT NULL",
    "ai_agents": f"{_BYPASS} OR {_ROOT_GUC} IS NOT NULL",
}


def schema_statements() -> list[str]:
    """返回建表 + 索引 + RLS 的幂等 DDL（启动时在 bypass 作用域执行）。"""
    statements = [
        """
        CREATE TABLE IF NOT EXISTS ledger_events (
            id BIGSERIAL PRIMARY KEY,
            session_id TEXT NOT NULL,
            seq INTEGER NOT NULL,
            root_tenant_id TEXT NOT NULL,
            event_type TEXT NOT NULL,
            payload_json JSONB NOT NULL,
            trace_id TEXT NOT NULL,
            agent_id TEXT NOT NULL DEFAULT '',
            agent_version TEXT NOT NULL DEFAULT '',
            tokens INTEGER NOT NULL DEFAULT 0,
            created_at TIMESTAMPTZ NOT NULL,
            UNIQUE (session_id, root_tenant_id, seq)
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_ledger_sess ON ledger_events(session_id, root_tenant_id, seq)",
        """
        CREATE TABLE IF NOT EXISTS ai_sessions (
            id TEXT PRIMARY KEY,
            root_tenant_id TEXT NOT NULL,
            user_id TEXT NOT NULL,
            title TEXT NOT NULL,
            provider_id TEXT,
            enable_rag BOOLEAN NOT NULL DEFAULT TRUE,
            enabled_tools_json JSONB,
            total_tokens INTEGER NOT NULL DEFAULT 0,
            updated_at DOUBLE PRECISION NOT NULL
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_sessions_tenant_user_upd "
        "ON ai_sessions(root_tenant_id, user_id, updated_at DESC)",
        """
        CREATE TABLE IF NOT EXISTS ai_providers (
            id TEXT PRIMARY KEY,
            root_tenant_id TEXT,
            name TEXT NOT NULL,
            provider_type TEXT NOT NULL,
            base_url TEXT NOT NULL,
            model_name TEXT NOT NULL,
            api_key_enc TEXT,
            context_window INTEGER NOT NULL DEFAULT 32768,
            timeout_sec DOUBLE PRECISION NOT NULL DEFAULT 45.0,
            is_default BOOLEAN NOT NULL DEFAULT FALSE,
            is_enabled BOOLEAN NOT NULL DEFAULT TRUE
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS ai_eval_cases (
            id TEXT PRIMARY KEY,
            payload_json JSONB NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS ai_eval_runs (
            run_id TEXT PRIMARY KEY,
            created_at DOUBLE PRECISION NOT NULL,
            payload_json JSONB NOT NULL
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_eval_runs_created ON ai_eval_runs(created_at DESC)",
        """
        CREATE TABLE IF NOT EXISTS ai_agents (
            id TEXT PRIMARY KEY,
            payload_json JSONB NOT NULL
        )
        """,
    ]
    for table in AI_TABLES:
        predicate = _RLS_PREDICATES[table]
        statements.append(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        statements.append(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        statements.append(f"DROP POLICY IF EXISTS {table}_tenant_isolation ON {table}")
        statements.append(
            f"CREATE POLICY {table}_tenant_isolation ON {table} "
            f"USING ({predicate}) WITH CHECK ({predicate})"
        )
    return statements


class PostgresSessionLedger:
    """实现 SessionLedger Protocol 的 PostgreSQL 账本 + 会话/渠道存储。

    方法名与 SQLite 适配器一致，但全部为异步（asyncpg 引擎）；
    路由层统一 await，SQLite 同步返回值经同一入口兼容。
    """

    def __init__(self, database_url: str) -> None:
        if not database_url.startswith(("postgresql", "postgres")):
            raise ValueError("AI_DATABASE_URL 必须是 PostgreSQL 连接串")
        self._engine: AsyncEngine = create_async_engine(
            database_url, **pool_kwargs(database_url)
        )
        attach_pg_rls_listener(self._engine)
        self._schema_ready = False

    async def init_schema(self) -> None:
        """幂等建表并启用 RLS；DDL 走系统 bypass 作用域。"""
        if self._schema_ready:
            return
        with system_bypass_scope():
            async with self._engine.begin() as conn:
                for statement in schema_statements():
                    await conn.execute(text(statement))
        self._schema_ready = True

    async def dispose(self) -> None:
        """释放连接池（测试与停机路径）。"""
        await self._engine.dispose()

    # ---- SessionLedger Protocol ----
    async def append(
        self,
        *,
        session_id: str,
        root_tenant_id: str,
        event_type: EventType,
        payload: dict[str, Any],
        trace_id: str,
        tokens: int = 0,
        agent_id: str = "",
        agent_version: str = "",
    ) -> LedgerEvent:
        now = datetime.now(UTC)
        async with self._engine.begin() as conn:
            # 同会话串行化取 seq：事务级咨询锁防并发双写同 seq，
            # 唯一约束再兜底（append-only 账本顺序不可乱）。
            await conn.execute(
                text("SELECT pg_advisory_xact_lock(hashtext(:key))"),
                {"key": f"{session_id}:{root_tenant_id}"},
            )
            row = (
                await conn.execute(
                    text(
                        """
                        INSERT INTO ledger_events(session_id, seq, root_tenant_id, event_type,
                                                  payload_json, trace_id, agent_id,
                                                  agent_version, tokens, created_at)
                        SELECT :session_id,
                               COALESCE(MAX(seq), 0) + 1,
                               :root_tenant_id, :event_type, CAST(:payload_json AS jsonb),
                               :trace_id, :agent_id, :agent_version, :tokens, :created_at
                        FROM ledger_events
                        WHERE session_id = :session_id AND root_tenant_id = :root_tenant_id
                        RETURNING seq
                        """
                    ),
                    {
                        "session_id": session_id,
                        "root_tenant_id": root_tenant_id,
                        "event_type": event_type.value,
                        "payload_json": json.dumps(payload, ensure_ascii=False, default=str),
                        "trace_id": trace_id,
                        "agent_id": agent_id,
                        "agent_version": agent_version,
                        "tokens": int(tokens),
                        "created_at": now,
                    },
                )
            ).fetchone()
        assert row is not None
        return LedgerEvent(
            session_id=session_id,
            seq=int(row[0]),
            root_tenant_id=root_tenant_id,
            event_type=event_type,
            payload=payload,
            trace_id=trace_id,
            agent_id=agent_id,
            agent_version=agent_version,
            tokens=tokens,
            created_at=now,
        )

    async def list_events(
        self,
        *,
        session_id: str,
        root_tenant_id: str,
        limit: int = 200,
    ) -> list[LedgerEvent]:
        async with self._engine.connect() as conn:
            rows = (
                await conn.execute(
                    text(
                        """
                        SELECT session_id, seq, root_tenant_id, event_type, payload_json,
                               trace_id, agent_id, agent_version, tokens, created_at
                        FROM ledger_events
                        WHERE session_id = :session_id AND root_tenant_id = :root_tenant_id
                        ORDER BY seq ASC
                        LIMIT :limit
                        """
                    ),
                    {
                        "session_id": session_id,
                        "root_tenant_id": root_tenant_id,
                        "limit": int(limit),
                    },
                )
            ).mappings().fetchall()
        return [
            LedgerEvent(
                session_id=r["session_id"],
                seq=int(r["seq"]),
                root_tenant_id=r["root_tenant_id"],
                event_type=EventType(r["event_type"]),
                payload=r["payload_json"]
                if isinstance(r["payload_json"], dict)
                else json.loads(r["payload_json"]),
                trace_id=r["trace_id"],
                agent_id=r["agent_id"] or "",
                agent_version=r["agent_version"] or "",
                tokens=int(r["tokens"]),
                created_at=r["created_at"],
            )
            for r in rows
        ]

    async def import_ledger_event(self, data: dict[str, Any]) -> bool:
        """存量迁移专用：按原 seq 幂等导入一条账本事件，已存在跳过。"""
        with system_bypass_scope():
            async with self._engine.begin() as conn:
                result = await conn.execute(
                    text(
                        """
                        INSERT INTO ledger_events(session_id, seq, root_tenant_id, event_type,
                                                  payload_json, trace_id, agent_id,
                                                  agent_version, tokens, created_at)
                        VALUES (:session_id, :seq, :root_tenant_id, :event_type,
                                CAST(:payload_json AS jsonb), :trace_id, :agent_id,
                                :agent_version, :tokens, :created_at)
                        ON CONFLICT (session_id, root_tenant_id, seq) DO NOTHING
                        """
                    ),
                    data,
                )
        return bool(result.rowcount)

    # ---- 会话持久化 ----
    async def save_session(self, data: dict[str, Any]) -> None:
        async with self._engine.begin() as conn:
            await conn.execute(
                text(
                    """
                    INSERT INTO ai_sessions(id, root_tenant_id, user_id, title, provider_id,
                                            enable_rag, enabled_tools_json, total_tokens, updated_at)
                    VALUES (:id, :root_tenant_id, :user_id, :title, :provider_id, :enable_rag,
                            CAST(:enabled_tools_json AS jsonb), :total_tokens, :updated_at)
                    ON CONFLICT(id) DO UPDATE SET
                        title = EXCLUDED.title,
                        provider_id = EXCLUDED.provider_id,
                        enable_rag = EXCLUDED.enable_rag,
                        enabled_tools_json = EXCLUDED.enabled_tools_json,
                        total_tokens = EXCLUDED.total_tokens,
                        updated_at = EXCLUDED.updated_at
                    """
                ),
                {
                    "id": data["id"],
                    "root_tenant_id": data["root_tenant_id"],
                    "user_id": data["user_id"],
                    "title": data["title"],
                    "provider_id": data.get("provider_id"),
                    "enable_rag": bool(data.get("enable_rag", True)),
                    "enabled_tools_json": (
                        json.dumps(data["enabled_tools"])
                        if data.get("enabled_tools") is not None
                        else None
                    ),
                    "total_tokens": int(data.get("total_tokens", 0)),
                    "updated_at": float(data.get("updated_at", 0.0)),
                },
            )

    async def load_all_sessions(self) -> list[dict[str, Any]]:
        """启动恢复全部会话（系统路径，bypass 作用域跨集团读取）。"""
        with system_bypass_scope():
            async with self._engine.connect() as conn:
                rows = (
                    await conn.execute(
                        text("SELECT * FROM ai_sessions ORDER BY updated_at DESC")
                    )
                ).mappings().fetchall()
        return [
            {
                "id": r["id"],
                "root_tenant_id": r["root_tenant_id"],
                "user_id": r["user_id"],
                "title": r["title"],
                "provider_id": r["provider_id"],
                "enable_rag": bool(r["enable_rag"]),
                "enabled_tools": r["enabled_tools_json"],
                "total_tokens": int(r["total_tokens"]),
                "updated_at": float(r["updated_at"]),
            }
            for r in rows
        ]

    # ---- 加密模型渠道持久化 ----
    async def save_provider(self, data: dict[str, Any]) -> None:
        async with self._engine.begin() as conn:
            await conn.execute(
                text(
                    """
                    INSERT INTO ai_providers(id, root_tenant_id, name, provider_type, base_url,
                                             model_name, api_key_enc, context_window,
                                             timeout_sec, is_default, is_enabled)
                    VALUES (:id, :root_tenant_id, :name, :provider_type, :base_url,
                            :model_name, :api_key_enc, :context_window, :timeout_sec,
                            :is_default, :is_enabled)
                    ON CONFLICT(id) DO UPDATE SET
                        name = EXCLUDED.name,
                        provider_type = EXCLUDED.provider_type,
                        base_url = EXCLUDED.base_url,
                        model_name = EXCLUDED.model_name,
                        api_key_enc = EXCLUDED.api_key_enc,
                        context_window = EXCLUDED.context_window,
                        timeout_sec = EXCLUDED.timeout_sec,
                        is_default = EXCLUDED.is_default,
                        is_enabled = EXCLUDED.is_enabled
                    """
                ),
                {
                    "id": data["id"],
                    "root_tenant_id": data.get("root_tenant_id"),
                    "name": data["name"],
                    "provider_type": data["provider_type"],
                    "base_url": data["base_url"],
                    "model_name": data["model_name"],
                    "api_key_enc": data.get("api_key_enc"),
                    "context_window": int(data.get("context_window", 32768)),
                    "timeout_sec": float(data.get("timeout_sec", 45.0)),
                    "is_default": bool(data.get("is_default")),
                    "is_enabled": bool(data.get("is_enabled", True)),
                },
            )

    async def delete_provider(self, provider_id: str) -> None:
        async with self._engine.begin() as conn:
            await conn.execute(
                text("DELETE FROM ai_providers WHERE id = :id"), {"id": provider_id}
            )

    async def load_all_providers(self) -> list[dict[str, Any]]:
        """启动恢复全部渠道（系统路径，bypass 作用域跨集团读取）。"""
        with system_bypass_scope():
            async with self._engine.connect() as conn:
                rows = (
                    await conn.execute(text("SELECT * FROM ai_providers"))
                ).mappings().fetchall()
        return [
            {
                "id": r["id"],
                "root_tenant_id": r["root_tenant_id"],
                "name": r["name"],
                "provider_type": r["provider_type"],
                "base_url": r["base_url"],
                "model_name": r["model_name"],
                "api_key_enc": r["api_key_enc"],
                "context_window": int(r["context_window"]),
                "timeout_sec": float(r["timeout_sec"]),
                "is_default": bool(r["is_default"]),
                "is_enabled": bool(r["is_enabled"]),
            }
            for r in rows
        ]

    # ---- AI 评测集与回归历史持久化 ----
    async def save_eval_case(self, case_dict: dict[str, Any]) -> None:
        async with self._engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO ai_eval_cases(id, payload_json) "
                    "VALUES (:id, CAST(:payload_json AS jsonb)) "
                    "ON CONFLICT(id) DO UPDATE SET payload_json = EXCLUDED.payload_json"
                ),
                {
                    "id": case_dict["id"],
                    "payload_json": json.dumps(case_dict, ensure_ascii=False),
                },
            )

    async def delete_eval_case(self, case_id: str) -> None:
        async with self._engine.begin() as conn:
            await conn.execute(
                text("DELETE FROM ai_eval_cases WHERE id = :id"), {"id": case_id}
            )

    async def load_eval_cases(self) -> list[dict[str, Any]]:
        with system_bypass_scope():
            async with self._engine.connect() as conn:
                rows = (
                    await conn.execute(text("SELECT payload_json FROM ai_eval_cases"))
                ).fetchall()
        return [r[0] if isinstance(r[0], dict) else json.loads(r[0]) for r in rows]

    async def save_eval_run(self, run_dict: dict[str, Any]) -> None:
        async with self._engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO ai_eval_runs(run_id, created_at, payload_json) "
                    "VALUES (:run_id, :created_at, CAST(:payload_json AS jsonb)) "
                    "ON CONFLICT(run_id) DO UPDATE SET payload_json = EXCLUDED.payload_json"
                ),
                {
                    "run_id": run_dict["run_id"],
                    "created_at": float(run_dict["created_at"]),
                    "payload_json": json.dumps(run_dict, ensure_ascii=False),
                },
            )

    async def load_eval_runs(self, limit: int = 30) -> list[dict[str, Any]]:
        with system_bypass_scope():
            async with self._engine.connect() as conn:
                rows = (
                    await conn.execute(
                        text(
                            "SELECT payload_json FROM ai_eval_runs "
                            "ORDER BY created_at DESC LIMIT :limit"
                        ),
                        {"limit": int(limit)},
                    )
                ).fetchall()
        return [r[0] if isinstance(r[0], dict) else json.loads(r[0]) for r in rows]

    # ---- 专家 Agent 持久化 ----
    async def save_agent(self, agent_dict: dict[str, Any]) -> None:
        async with self._engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO ai_agents(id, payload_json) "
                    "VALUES (:id, CAST(:payload_json AS jsonb)) "
                    "ON CONFLICT(id) DO UPDATE SET payload_json = EXCLUDED.payload_json"
                ),
                {
                    "id": agent_dict["id"],
                    "payload_json": json.dumps(agent_dict, ensure_ascii=False),
                },
            )

    async def delete_agent(self, agent_id: str) -> None:
        async with self._engine.begin() as conn:
            await conn.execute(
                text("DELETE FROM ai_agents WHERE id = :id"), {"id": agent_id}
            )

    async def load_agents(self) -> list[dict[str, Any]]:
        with system_bypass_scope():
            async with self._engine.connect() as conn:
                rows = (
                    await conn.execute(text("SELECT payload_json FROM ai_agents"))
                ).fetchall()
        return [r[0] if isinstance(r[0], dict) else json.loads(r[0]) for r in rows]
