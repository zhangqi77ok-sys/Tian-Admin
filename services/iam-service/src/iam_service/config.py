"""Configuration for IAM microservice."""

from __future__ import annotations

import base64
import hashlib

from pydantic_settings import BaseSettings, SettingsConfigDict


class IAMSettings(BaseSettings):
    """Runtime settings for iam-service."""

    model_config = SettingsConfigDict(env_prefix="IAM_", extra="ignore")

    service_name: str = "iam-service"
    database_url: str = (
        "postgresql+asyncpg://postgres:postgres@localhost:5432/ehs_iam_catalog_db"
    )
    jwt_secret: str = "dev-iam-jwt-secret-change-in-production-32bytes"
    jwt_algorithm: str = "HS256"
    jwt_issuer: str = "ehs-iam-service"
    access_token_ttl_seconds: int = 86400
    refresh_token_ttl_seconds: int = 604800
    internal_context_secret: str = "dev-internal-context-hmac-secret-32bytes"
    field_encryption_key: str = ""
    blind_index_secret: str = "dev-blind-index-hmac-secret-32bytes"
    step_up_mfa_ttl_seconds: int = 300
    pbkdf2_iterations: int = 100_000
    default_shard_key: str = "shard_01"

    def get_encryption_key_bytes(self) -> bytes:
        """Return a 32-byte AES-256 key derived from configuration."""
        if self.field_encryption_key:
            raw = self.field_encryption_key.encode("utf-8")
            try:
                decoded = base64.urlsafe_b64decode(raw)
                if len(decoded) == 32:
                    return decoded
            except Exception:
                pass
            return hashlib.sha256(raw).digest()
        return hashlib.sha256(self.jwt_secret.encode("utf-8")).digest()

    def get_encryption_key_str(self) -> str:
        """Return a urlsafe base64-encoded 32-byte key string."""
        return base64.urlsafe_b64encode(self.get_encryption_key_bytes()).decode("ascii")
