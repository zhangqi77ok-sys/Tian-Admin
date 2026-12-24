"""Production ASGI entrypoint for workflow-service (`uvicorn workflow_service.asgi:app`)."""

from __future__ import annotations

import os

from workflow_service.main import create_workflow_app

app = create_workflow_app(
    database_url=os.getenv(
        "WORKFLOW_DATABASE_URL",
        "postgresql+asyncpg://ehs:ehs_dev_password@postgres:5432/tian_workflow_db",
    ),
    auto_create_schema=os.getenv("AUTO_CREATE_SCHEMA", "true").lower() == "true",
)
