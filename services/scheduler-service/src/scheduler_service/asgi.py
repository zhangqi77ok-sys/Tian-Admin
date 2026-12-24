"""Production ASGI entrypoint for scheduler-service (`uvicorn scheduler_service.asgi:app`)."""

from __future__ import annotations

from scheduler_service.main import create_scheduler_app

app = create_scheduler_app()
