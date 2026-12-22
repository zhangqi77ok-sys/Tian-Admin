"""Production ASGI entrypoint for iam-service (`uvicorn iam_service.asgi:app`)."""

from __future__ import annotations

import os

from fastapi import FastAPI

from iam_service.config import IAMSettings
from iam_service.main import DEFAULT_CORS_ORIGINS, create_app


def _parse_cors_origins(raw: str | None) -> list[str]:
    if not raw:
        return list(DEFAULT_CORS_ORIGINS)
    origins = [item.strip() for item in raw.split(",") if item.strip()]
    return origins or list(DEFAULT_CORS_ORIGINS)


def create_production_app() -> FastAPI:
    """Build the production FastAPI application from environment variables.

    Supported environment variables:
      - IAM_DATABASE_URL: PostgreSQL asyncpg URL (defaults to in-memory SQLite for local fallback)
      - INTERNAL_AUTH_SECRET (fallback: TIAN_INTERNAL_SECRET, IAM_INTERNAL_CONTEXT_SECRET)
      - JWT_SECRET (fallback: IAM_JWT_SECRET)
      - CORS_ORIGINS: comma-separated allowed browser origins
    """
    db_url = os.getenv("IAM_DATABASE_URL", "").strip()
    is_default_sqlite = not db_url
    if is_default_sqlite:
        db_url = "sqlite+aiosqlite:///:memory:"

    base_settings = IAMSettings()
    internal_secret = (
        os.getenv("INTERNAL_AUTH_SECRET")
        or os.getenv("TIAN_INTERNAL_SECRET")
        or os.getenv("IAM_INTERNAL_CONTEXT_SECRET")
        or base_settings.internal_context_secret
    )
    jwt_secret = (
        os.getenv("JWT_SECRET")
        or os.getenv("IAM_JWT_SECRET")
        or base_settings.jwt_secret
    )
    cors_origins = _parse_cors_origins(os.getenv("CORS_ORIGINS"))

    settings = base_settings.model_copy(
        update={
            "database_url": db_url,
            "internal_context_secret": internal_secret,
            "jwt_secret": jwt_secret,
        }
    )

    return create_app(
        database_url=db_url,
        settings=settings,
        auto_create_schema=db_url.startswith("sqlite"),
        cors_origins=cors_origins,
    )


app = create_production_app()
