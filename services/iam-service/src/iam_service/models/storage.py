"""Dynamic Storage Channel Config and Immutable Stored File metadata models."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from iam_service.models.base import IAMBase, PortableJSON, TimestampMixin, new_id


class StorageConfig(IAMBase, TimestampMixin):
    """Dynamic file upload channel profile (LOCAL, MINIO, S3, ALIYUN_OSS, TENCENT_COS)."""

    __tablename__ = "iam_storage_configs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    provider_type: Mapped[str] = mapped_column(String(32), nullable=False, default="LOCAL")
    endpoint: Mapped[str | None] = mapped_column(String(512), nullable=True)
    region: Mapped[str | None] = mapped_column(String(64), nullable=True)
    bucket: Mapped[str | None] = mapped_column(String(128), nullable=True)
    base_prefix: Mapped[str] = mapped_column(String(256), nullable=False, default="uploads")
    access_key: Mapped[str | None] = mapped_column(String(256), nullable=True)
    secret_key_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    custom_domain: Mapped[str | None] = mapped_column(String(512), nullable=True)
    config_json: Mapped[dict[str, Any]] = mapped_column(
        PortableJSON, nullable=False, default=dict
    )
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    remark: Mapped[str | None] = mapped_column(Text, nullable=True)


class StoredFile(IAMBase):
    """Immutable file record bound to the original storage channel that stored it."""

    __tablename__ = "iam_stored_files"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    tenant_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    root_tenant_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    storage_config_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("iam_storage_configs.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    provider_type: Mapped[str] = mapped_column(String(32), nullable=False)
    bucket: Mapped[str | None] = mapped_column(String(128), nullable=True)
    object_key: Mapped[str] = mapped_column(String(512), nullable=False)
    biz_type: Mapped[str] = mapped_column(String(64), nullable=False, default="GENERAL")
    biz_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    original_name: Mapped[str] = mapped_column(String(255), nullable=False)
    content_type: Mapped[str] = mapped_column(
        String(128), nullable=False, default="application/octet-stream"
    )
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    uploaded_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        Index("ix_iam_stored_files_biz", "biz_type", "biz_id"),
    )
