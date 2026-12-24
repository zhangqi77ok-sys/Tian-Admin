"""Production ASGI entrypoint for form-service (`uvicorn form_service.asgi:app`)."""

from __future__ import annotations

import os

from form_service.main import create_form_app

app = create_form_app(
    database_url=os.getenv(
        "FORM_DATABASE_URL",
        "postgresql+asyncpg://ehs:ehs_dev_password@postgres:5432/tian_form_db",
    ),
    auto_create_schema=os.getenv("AUTO_CREATE_SCHEMA", "true").lower() == "true",
)
