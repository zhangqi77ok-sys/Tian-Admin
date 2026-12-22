"""Cryptographic utilities for passwords, API keys, refresh tokens, and TOTP MFA."""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
from datetime import UTC, datetime

import pyotp


def ensure_utc(dt: datetime | None) -> datetime | None:
    """Normalize naive datetimes (e.g. from SQLite) to UTC-aware datetimes."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def utc_now() -> datetime:
    """Return current timezone-aware UTC datetime."""
    return datetime.now(UTC)


def hash_password(password: str, *, iterations: int = 100_000) -> str:
    """Hash a password using PBKDF2-HMAC-SHA256 with a random 16-byte salt."""
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    salt_b64 = base64.urlsafe_b64encode(salt).decode("ascii")
    dk_b64 = base64.urlsafe_b64encode(dk).decode("ascii")
    return f"pbkdf2_sha256${iterations}${salt_b64}${dk_b64}"


def verify_password(password: str, password_hash: str | None) -> bool:
    """Verify a plaintext password against a stored PBKDF2-HMAC-SHA256 hash."""
    if not password_hash:
        return False
    parts = password_hash.split("$")
    if len(parts) != 4 or parts[0] != "pbkdf2_sha256":
        return False
    try:
        iterations = int(parts[1])
        salt = base64.urlsafe_b64decode(parts[2].encode("ascii"))
        expected = base64.urlsafe_b64decode(parts[3].encode("ascii"))
    except Exception:
        return False
    computed = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return hmac.compare_digest(computed, expected)


def hash_token(raw_token: str) -> str:
    """Return hex SHA-256 hash of a high-entropy token (refresh token or API key)."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def generate_opaque_token(prefix: str = "") -> str:
    """Generate a cryptographically secure random opaque token."""
    body = secrets.token_urlsafe(32)
    return f"{prefix}{body}" if prefix else body


def generate_totp_secret() -> str:
    """Generate a base32 TOTP secret."""
    return pyotp.random_base32()


def verify_totp_code(secret: str, code: str, *, valid_window: int = 1) -> bool:
    """Verify a 6-digit TOTP code against a base32 secret."""
    totp = pyotp.TOTP(secret)
    return bool(totp.verify(code.strip(), valid_window=valid_window))


def build_totp_provisioning_uri(secret: str, username: str, issuer: str = "EHS-IAM") -> str:
    """Build an otpauth:// URI for authenticator enrollment."""
    return pyotp.TOTP(secret).provisioning_uri(name=username, issuer_name=issuer)


def is_path_within(target_path: str, allowed_prefix: str) -> bool:
    """Check materialized dot-path containment: target is equal to or descendant of prefix."""
    if not target_path or not allowed_prefix:
        return False
    return target_path == allowed_prefix or target_path.startswith(f"{allowed_prefix}.")


def sanitize_path_label(code: str) -> str:
    """Convert a tenant/org code into a valid ltree label (alphanumeric + underscore)."""
    cleaned = "".join(ch.lower() if ch.isalnum() else "_" for ch in code.strip())
    while "__" in cleaned:
        cleaned = cleaned.replace("__", "_")
    cleaned = cleaned.strip("_")
    if not cleaned:
        cleaned = "node"
    if cleaned[0].isdigit():
        cleaned = f"n_{cleaned}"
    return cleaned
