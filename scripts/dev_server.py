"""Unified zero-Docker local development launcher for Tian-Admin v2 microservices.

Boots all 5 pure-Python v2 services in one asyncio process with a shared InMemoryEventBroker:
  - iam-service       (:8001)
  - form-service      (:8003)
  - workflow-service  (:8004)
  - scheduler-service (:8005)
  - ai-service        (:8006)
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
from ai_service.main import create_ai_app
from fastapi import FastAPI
from form_service.main import create_form_app
from scheduler_service.main import create_scheduler_app
from tian_auth_sdk.events import InMemoryEventBus
from tian_auth_sdk.telemetry import InMemoryTraceStore, set_global_trace_exporter
from tian_kernel.authz import InMemoryRebacProvider
from tian_kernel.messaging import InMemoryEventBroker
from workflow_service.main import create_workflow_app


@dataclass
class DevRuntime:
    """In-process dev runtime holding all v2 FastAPI apps, shared broker, and demo metadata."""

    iam_app: FastAPI
    form_app: FastAPI
    workflow_app: FastAPI
    scheduler_app: FastAPI
    ai_app: FastAPI
    trace_store: InMemoryTraceStore
    event_bus: InMemoryEventBus
    kernel_broker: InMemoryEventBroker
    demo_meta: dict[str, Any]


def _default_sqlite_url(filename: str, *, in_memory: bool) -> str:
    if in_memory:
        return "sqlite+aiosqlite:///:memory:"
    data_dir = Path(".dev_data").resolve()
    data_dir.mkdir(parents=True, exist_ok=True)
    return f"sqlite+aiosqlite:///{(data_dir / filename).as_posix()}"


async def _maybe_await(result: Any) -> Any:
    if inspect.isawaitable(result):
        return await result
    return result


async def build_dev_runtime(*, in_memory: bool = False) -> DevRuntime:
    """构建本地开发运行时：建表并写入演示种子（仅限本机开发）。

    本启动器本身就是显式的本地开发入口，故默认声明开发密钥
    opt-in；已通过环境变量注入真实密钥时不受影响。绝不能把
    本启动器或该开关用于共享/生产环境。
    """
    os.environ.setdefault("TIAN_ALLOW_DEV_SECRETS", "true")
    from iam_service.config import IAMSettings
    from iam_service.main import create_app as create_iam_app

    iam_db_url = os.getenv(
        "IAM_DATABASE_URL", _default_sqlite_url("ehs_iam_catalog.db", in_memory=in_memory)
    )
    form_db_url = os.getenv(
        "FORM_DATABASE_URL", _default_sqlite_url("tian_form.db", in_memory=in_memory)
    )
    wf_db_url = os.getenv(
        "WORKFLOW_DATABASE_URL", _default_sqlite_url("tian_workflow.db", in_memory=in_memory)
    )

    settings = IAMSettings(database_url=iam_db_url)
    trace_store = InMemoryTraceStore()
    set_global_trace_exporter(trace_store)
    event_bus = InMemoryEventBus()
    kernel_broker = InMemoryEventBroker()
    rebac = InMemoryRebacProvider()

    iam_app = create_iam_app(
        database_url=iam_db_url,
        event_bus=event_bus,
        settings=settings,
        trace_store=trace_store,
        auto_create_schema=False,
    )
    await iam_app.state.db.init_schema()

    form_app = create_form_app(
        database_url=form_db_url,
        broker=kernel_broker,
        auto_create_schema=True,
    )
    workflow_app = create_workflow_app(
        database_url=wf_db_url,
        broker=kernel_broker,
        rebac=rebac,
        auto_create_schema=True,
    )
    scheduler_app = create_scheduler_app(broker=kernel_broker)
    ai_app = create_ai_app(broker=kernel_broker)

    demo_meta: dict[str, Any] = {}
    iam_seed_mod = importlib.import_module("iam_service.seed")
    seed_demo_data = getattr(iam_seed_mod, "seed_demo_data", None)
    if callable(seed_demo_data):
        seeded = await _maybe_await(seed_demo_data(iam_app))
        if isinstance(seeded, dict):
            demo_meta.update(seeded)

    return DevRuntime(
        iam_app=iam_app,
        form_app=form_app,
        workflow_app=workflow_app,
        scheduler_app=scheduler_app,
        ai_app=ai_app,
        trace_store=trace_store,
        event_bus=event_bus,
        kernel_broker=kernel_broker,
        demo_meta=demo_meta,
    )


async def run_dev_servers() -> None:
    """Boot all v2 backend services concurrently in one local process."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    host = os.getenv("DEV_HOST", "127.0.0.1")
    in_memory = os.getenv("DEV_USE_MEMORY_DB", "0") == "1"

    runtime = await build_dev_runtime(in_memory=in_memory)

    ports = {
        "iam": int(os.getenv("IAM_PORT", "8001")),
        "form": int(os.getenv("FORM_PORT", "8003")),
        "workflow": int(os.getenv("WORKFLOW_PORT", "8004")),
        "scheduler": int(os.getenv("SCHEDULER_PORT", "8005")),
        "ai": int(os.getenv("AI_PORT", "8006")),
    }

    print("=" * 72)
    print("Tian-Admin v2 Microservices — Zero-Docker Local Dev Cluster")
    print(f"  iam-service       : http://{host}:{ports['iam']}  (docs: /docs)")
    print(f"  form-service      : http://{host}:{ports['form']}  (docs: /docs)")
    print(f"  workflow-service  : http://{host}:{ports['workflow']}  (docs: /docs)")
    print(f"  scheduler-service : http://{host}:{ports['scheduler']}  (docs: /docs)")
    print(f"  ai-service        : http://{host}:{ports['ai']}  (docs: /docs)")
    print("=" * 72)

    servers = [
        uvicorn.Server(uvicorn.Config(runtime.iam_app, host=host, port=ports["iam"], log_level="info")),
        uvicorn.Server(uvicorn.Config(runtime.form_app, host=host, port=ports["form"], log_level="info")),
        uvicorn.Server(
            uvicorn.Config(runtime.workflow_app, host=host, port=ports["workflow"], log_level="info")
        ),
        uvicorn.Server(
            uvicorn.Config(runtime.scheduler_app, host=host, port=ports["scheduler"], log_level="info")
        ),
        uvicorn.Server(uvicorn.Config(runtime.ai_app, host=host, port=ports["ai"], log_level="info")),
    ]
    try:
        await asyncio.gather(*(s.serve() for s in servers))
    finally:
        await runtime.iam_app.state.db.dispose()


if __name__ == "__main__":
    asyncio.run(run_dev_servers())
