"""Production ASGI entrypoint for ai-service (`uvicorn ai_service.asgi:app`)."""

from __future__ import annotations

from ai_service.main import create_ai_app

app = create_ai_app()
