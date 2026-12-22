"""Unified local development server launching iam-service (:8001).

Runs without Docker by default using SQLite (`iam_catalog.db` or in-memory),
with an in-process EventBus and InMemoryTraceStore for full-chain tracing.

Environment overrides:
  - IAM_DATABASE_URL: e.g. postgresql+asyncpg://ehs:ehs_dev_password@localhost:5432/ehs_iam_catalog_db
  - DEV_USE_MEMORY_DB: set to "1" to run completely in-memory instead of `.dev_data/` SQLite file
  - IAM_PORT (default 8001), DEV_HOST (default 127.0.0.1)
"""

from __future__ import annotations

import asyncio
import importlib
import inspect
import logging
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import FastAPI
from tian_auth_sdk.events import InMemoryEventBus
from tian_auth_sdk.telemetry import InMemoryTraceStore, set_global_trace_exporter


@dataclass
class DevRuntime:
    """In-process dev runtime holding the IAM FastAPI app, trace store, event bus, and demo metadata."""

    iam_app: FastAPI
    trace_store: InMemoryTraceStore
    event_bus: InMemoryEventBus
    demo_meta: dict[str, Any]


def _default_sqlite_url(*, in_memory: bool) -> str:
    if in_memory:
        return "sqlite+aiosqlite:///:memory:"
    data_dir = Path(".dev_data").resolve()
    data_dir.mkdir(parents=True, exist_ok=True)
    return f"sqlite+aiosqlite:///{(data_dir / 'ehs_iam_catalog.db').as_posix()}"


async def _maybe_await(result: Any) -> Any:
    if inspect.isawaitable(result):
        return await result
    return result


async def build_dev_runtime(*, in_memory: bool = False) -> DevRuntime:
    """Create, initialize schema, and seed demo data for iam-service."""
    from iam_service.config import IAMSettings
    from iam_service.main import create_app as create_iam_app

    iam_db_url = os.getenv("IAM_DATABASE_URL", _default_sqlite_url(in_memory=in_memory))
    settings = IAMSettings(database_url=iam_db_url)
    internal_secret = os.getenv("TIAN_INTERNAL_SECRET", settings.internal_context_secret)
    if internal_secret != settings.internal_context_secret:
        settings = IAMSettings(
            database_url=iam_db_url,
            internal_context_secret=internal_secret,
        )

    trace_store = InMemoryTraceStore()
    set_global_trace_exporter(trace_store)
    event_bus = InMemoryEventBus()

    iam_app = create_iam_app(
        database_url=iam_db_url,
        event_bus=event_bus,
        settings=settings,
        trace_store=trace_store,
        auto_create_schema=False,
    )
    await iam_app.state.db.init_schema()

    demo_meta: dict[str, Any] = {}
    iam_seed_mod = importlib.import_module("iam_service.seed")
    seed_demo_data = getattr(iam_seed_mod, "seed_demo_data", None)
    if callable(seed_demo_data):
        seeded = await _maybe_await(seed_demo_data(iam_app))
        if isinstance(seeded, dict):
            demo_meta.update(seeded)

    return DevRuntime(
        iam_app=iam_app,
        trace_store=trace_store,
        event_bus=event_bus,
        demo_meta=demo_meta,
    )


async def run_dev_servers() -> None:
    """Boot iam-service (:8001)."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    host = os.getenv("DEV_HOST", "127.0.0.1")
    iam_port = int(os.getenv("IAM_PORT", "8001"))
    in_memory = os.getenv("DEV_USE_MEMORY_DB", "0") == "1"

    runtime = await build_dev_runtime(in_memory=in_memory)

    print("=" * 72)
    print("Enterprise Multi-Tenant Admin Platform — Local Dev Server")
    print(f"  IAM Control Plane : http://{host}:{iam_port}  (docs: /docs)")
    print(f"  Storage Mode      : {'in-memory SQLite' if in_memory else '.dev_data/ SQLite / env PG'}")
    print("=" * 72)

    iam_server = uvicorn.Server(
        uvicorn.Config(runtime.iam_app, host=host, port=iam_port, log_level="info")
    )
    try:
        await iam_server.serve()
    finally:
        await runtime.iam_app.state.db.dispose()


def main() -> None:
    asyncio.run(run_dev_servers())


if __name__ == "__main__":
    main()
