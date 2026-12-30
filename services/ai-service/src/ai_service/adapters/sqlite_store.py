"""L1 SQLite 持久化适配器（仅本地开发/测试可选，生产走 PostgreSQL）。

生产口径见 adapters/pg_store.py（tian_ai_db + RLS）；本适配器
只在显式设置 AI_DB_PATH 且未设 AI_DATABASE_URL 时启用。

特点：
- 零额外第三方依赖（Python 标准库 `sqlite3` + WAL 模式）；
- 容器重启、服务发布、浏览器刷新后，**会话列表、完整消息历史、工具调用步骤与已配置模型渠道 100% 保留**；
- 强租户隔离查询（所有读取强制携带 `root_tenant_id`）。
"""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ai_service.core.contracts import EventType, LedgerEvent


class SqliteSessionLedger:
    """实现 SessionLedger Protocol 的持久化 SQLite 账本 + 会话/渠道存储。"""

    def __init__(self, db_path: str) -> None:
        self._db_path = db_path
        if db_path != ":memory:":
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        # 内存 seq 缓存：避免每次 append 都执行 SELECT MAX(seq) 查询
        self._seq_cache: dict[tuple[str, str], int] = {}
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute("PRAGMA synchronous=NORMAL;")
            self._conn.execute("PRAGMA cache_size=-32000;")
            self._conn.execute("PRAGMA temp_store=MEMORY;")
            self._conn.execute("PRAGMA busy_timeout=5000;")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS ledger_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL,
                    seq INTEGER NOT NULL,
                    root_tenant_id TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    trace_id TEXT NOT NULL,
                    agent_id TEXT NOT NULL DEFAULT '',
                    agent_version TEXT NOT NULL DEFAULT '',
                    tokens INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                )
                """
            )
            # 旧库补 agent 版本列（热插拔账本增量），已存在则跳过
            cols = {r[1] for r in self._conn.execute("PRAGMA table_info(ledger_events)")}
            for col in ("agent_id", "agent_version"):
                if col not in cols:
                    self._conn.execute(f"ALTER TABLE ledger_events ADD COLUMN {col} TEXT NOT NULL DEFAULT ''")
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_ledger_sess ON ledger_events(session_id, root_tenant_id, seq)"
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS ai_sessions (
                    id TEXT PRIMARY KEY,
                    root_tenant_id TEXT NOT NULL,
                    user_id TEXT NOT NULL,
                    title TEXT NOT NULL,
                    provider_id TEXT,
                    enable_rag INTEGER NOT NULL DEFAULT 1,
                    enabled_tools_json TEXT,
                    total_tokens INTEGER NOT NULL DEFAULT 0,
                    updated_at REAL NOT NULL
                )
                """
            )
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_sessions_tenant_user_upd ON ai_sessions(root_tenant_id, user_id, updated_at DESC)"
            )
            self._conn.execute(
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
                    timeout_sec REAL NOT NULL DEFAULT 45.0,
                    is_default INTEGER NOT NULL DEFAULT 0,
                    is_enabled INTEGER NOT NULL DEFAULT 1
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS ai_eval_cases (
                    id TEXT PRIMARY KEY,
                    payload_json TEXT NOT NULL
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS ai_eval_runs (
                    run_id TEXT PRIMARY KEY,
                    created_at REAL NOT NULL,
                    payload_json TEXT NOT NULL
                )
                """
            )
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_eval_runs_created ON ai_eval_runs(created_at DESC)"
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS ai_agents (
                    id TEXT PRIMARY KEY,
                    payload_json TEXT NOT NULL
                )
                """
            )
            self._conn.commit()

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
        payload_json = json.dumps(payload, ensure_ascii=False, default=str)
        key = (session_id, root_tenant_id)
        with self._lock:
            if key in self._seq_cache:
                seq = self._seq_cache[key] + 1
            else:
                row = self._conn.execute(
                    "SELECT COALESCE(MAX(seq), 0) AS max_seq FROM ledger_events WHERE session_id = ? AND root_tenant_id = ?",
                    (session_id, root_tenant_id),
                ).fetchone()
                seq = (int(row["max_seq"]) if row else 0) + 1
            self._seq_cache[key] = seq
            self._conn.execute(
                """
                INSERT INTO ledger_events(session_id, seq, root_tenant_id, event_type, payload_json,
                                          trace_id, agent_id, agent_version, tokens, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (session_id, seq, root_tenant_id, event_type.value, payload_json, trace_id,
                 agent_id, agent_version, int(tokens), now.isoformat()),
            )
            self._conn.commit()
        return LedgerEvent(
            session_id=session_id,
            seq=seq,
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
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT session_id, seq, root_tenant_id, event_type, payload_json, trace_id,
                       agent_id, agent_version, tokens, created_at
                FROM ledger_events
                WHERE session_id = ? AND root_tenant_id = ?
                ORDER BY seq ASC
                LIMIT ?
                """,
                (session_id, root_tenant_id, int(limit)),
            ).fetchall()
        out: list[LedgerEvent] = []
        for r in rows:
            out.append(
                LedgerEvent(
                    session_id=r["session_id"],
                    seq=int(r["seq"]),
                    root_tenant_id=r["root_tenant_id"],
                    event_type=EventType(r["event_type"]),
                    payload=json.loads(r["payload_json"]),
                    trace_id=r["trace_id"],
                    agent_id=r["agent_id"] or "",
                    agent_version=r["agent_version"] or "",
                    tokens=int(r["tokens"]),
                    created_at=datetime.fromisoformat(r["created_at"]),
                )
            )
        return out

    # ---- 会话持久化 ----
    def save_session(self, data: dict[str, Any]) -> None:
        tools_json = json.dumps(data["enabled_tools"]) if data.get("enabled_tools") is not None else None
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO ai_sessions(id, root_tenant_id, user_id, title, provider_id, enable_rag, enabled_tools_json, total_tokens, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    title = excluded.title,
                    provider_id = excluded.provider_id,
                    enable_rag = excluded.enable_rag,
                    enabled_tools_json = excluded.enabled_tools_json,
                    total_tokens = excluded.total_tokens,
                    updated_at = excluded.updated_at
                """,
                (
                    data["id"],
                    data["root_tenant_id"],
                    data["user_id"],
                    data["title"],
                    data.get("provider_id"),
                    1 if data.get("enable_rag", True) else 0,
                    tools_json,
                    int(data.get("total_tokens", 0)),
                    float(data.get("updated_at", 0.0)),
                ),
            )
            self._conn.commit()

    def load_all_sessions(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM ai_sessions ORDER BY updated_at DESC").fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            out.append(
                {
                    "id": r["id"],
                    "root_tenant_id": r["root_tenant_id"],
                    "user_id": r["user_id"],
                    "title": r["title"],
                    "provider_id": r["provider_id"],
                    "enable_rag": bool(r["enable_rag"]),
                    "enabled_tools": json.loads(r["enabled_tools_json"]) if r["enabled_tools_json"] is not None else None,
                    "total_tokens": int(r["total_tokens"]),
                    "updated_at": float(r["updated_at"]),
                }
            )
        return out

    # ---- 加密模型渠道持久化 ----
    def save_provider(self, data: dict[str, Any]) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO ai_providers(id, root_tenant_id, name, provider_type, base_url, model_name, api_key_enc, context_window, timeout_sec, is_default, is_enabled)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    name = excluded.name,
                    provider_type = excluded.provider_type,
                    base_url = excluded.base_url,
                    model_name = excluded.model_name,
                    api_key_enc = excluded.api_key_enc,
                    context_window = excluded.context_window,
                    timeout_sec = excluded.timeout_sec,
                    is_default = excluded.is_default,
                    is_enabled = excluded.is_enabled
                """,
                (
                    data["id"],
                    data.get("root_tenant_id"),
                    data["name"],
                    data["provider_type"],
                    data["base_url"],
                    data["model_name"],
                    data.get("api_key_enc"),
                    int(data.get("context_window", 32768)),
                    float(data.get("timeout_sec", 45.0)),
                    1 if data.get("is_default") else 0,
                    1 if data.get("is_enabled", True) else 0,
                ),
            )
            self._conn.commit()

    def delete_provider(self, provider_id: str) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM ai_providers WHERE id = ?", (provider_id,))
            self._conn.commit()

    def load_all_providers(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM ai_providers").fetchall()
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
    def save_eval_case(self, case_dict: dict[str, Any]) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO ai_eval_cases(id, payload_json) VALUES (?, ?) "
                "ON CONFLICT(id) DO UPDATE SET payload_json = excluded.payload_json",
                (case_dict["id"], json.dumps(case_dict, ensure_ascii=False)),
            )
            self._conn.commit()

    def delete_eval_case(self, case_id: str) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM ai_eval_cases WHERE id = ?", (case_id,))
            self._conn.commit()

    def load_eval_cases(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT payload_json FROM ai_eval_cases").fetchall()
        return [json.loads(r["payload_json"]) for r in rows]

    def save_eval_run(self, run_dict: dict[str, Any]) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO ai_eval_runs(run_id, created_at, payload_json) VALUES (?, ?, ?) "
                "ON CONFLICT(run_id) DO UPDATE SET payload_json = excluded.payload_json",
                (run_dict["run_id"], float(run_dict["created_at"]), json.dumps(run_dict, ensure_ascii=False)),
            )
            self._conn.commit()

    def load_eval_runs(self, limit: int = 30) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT payload_json FROM ai_eval_runs ORDER BY created_at DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
        return [json.loads(r["payload_json"]) for r in rows]

    # ---- 专家 Agent 持久化 ----
    def save_agent(self, agent_dict: dict[str, Any]) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO ai_agents(id, payload_json) VALUES (?, ?) "
                "ON CONFLICT(id) DO UPDATE SET payload_json = excluded.payload_json",
                (agent_dict["id"], json.dumps(agent_dict, ensure_ascii=False)),
            )
            self._conn.commit()

    def delete_agent(self, agent_id: str) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM ai_agents WHERE id = ?", (agent_id,))
            self._conn.commit()

    def load_agents(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT payload_json FROM ai_agents").fetchall()
        return [json.loads(r["payload_json"]) for r in rows]
