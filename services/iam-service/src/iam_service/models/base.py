"""Declarative base and portable column types for IAM SQLAlchemy 2.0 models."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import JSON, DateTime
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from tian_auth_sdk.sharding import generate_uuid7


def new_id() -> str:
    """Generate a time-ordered UUIDv7 string ID."""
    return str(generate_uuid7())


def utc_now() -> datetime:
    """Return timezone-aware UTC timestamp."""
    return datetime.now(UTC)


PortableJSON = JSON().with_variant(JSONB(), "postgresql")


class IAMBase(DeclarativeBase):
    """Base declarative class for all IAM catalog tables (ehs_iam_catalog_db)."""


class TimestampMixin:
    """Created/updated timestamp columns."""

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )
