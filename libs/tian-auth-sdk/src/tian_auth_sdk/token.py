"""JWT 访问令牌、带过期的 HMAC 签名内部上下文、AES-GCM 字段加密与盲索引。"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time
import uuid
from typing import Any

import jwt
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from pydantic import BaseModel

from tian_auth_sdk.context import TenantContext


class TokenError(ValueError):
    """Base error for token, signature, or crypto failures."""


class TokenExpiredError(TokenError):
    """Raised when a JWT access token has expired."""


class InvalidTokenError(TokenError):
    """Raised when a JWT access token is malformed or fails verification."""


class ContextSignatureError(TokenError):
    """Raised when a signed internal context header is missing, malformed, or tampered."""


class TokenConfig(BaseModel):
    """Configuration for issuing and verifying JWT access tokens."""

    secret_key: str
    algorithm: str = "HS256"
    access_token_ttl_seconds: int = 86400
    refresh_token_ttl_seconds: int = 604800
    issuer: str = "ehs-iam"
    audience: str | None = None


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(data: str) -> bytes:
    padding = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + padding)


def create_access_token(
    subject_or_ctx: TenantContext | dict[str, Any],
    config: TokenConfig,
    *,
    extra_claims: dict[str, Any] | None = None,
    ttl_seconds: int | None = None,
) -> str:
    """Issue a signed JWT access token from a TenantContext or claim dictionary."""
    now = int(time.time())
    ttl = ttl_seconds if ttl_seconds is not None else config.access_token_ttl_seconds

    if isinstance(subject_or_ctx, TenantContext):
        payload: dict[str, Any] = subject_or_ctx.model_dump(mode="json")
        payload.setdefault("sub", subject_or_ctx.user_id)
    else:
        payload = dict(subject_or_ctx)
        if "sub" not in payload and "user_id" in payload:
            payload["sub"] = payload["user_id"]

    if extra_claims:
        payload.update(extra_claims)

    payload.setdefault("jti", str(uuid.uuid4()))
    payload["iss"] = config.issuer
    payload["iat"] = now
    payload["exp"] = now + ttl
    if config.audience:
        payload["aud"] = config.audience

    return jwt.encode(payload, config.secret_key, algorithm=config.algorithm)


def verify_access_token(token: str, config: TokenConfig) -> dict[str, Any]:
    """Verify a JWT access token and return its decoded claims."""
    options: dict[str, Any] = {"verify_aud": bool(config.audience)}
    try:
        decoded = jwt.decode(
            token,
            config.secret_key,
            algorithms=[config.algorithm],
            issuer=config.issuer,
            audience=config.audience,
            options=options,
        )
    except jwt.ExpiredSignatureError as exc:
        raise TokenExpiredError("Access token has expired.") from exc
    except jwt.InvalidTokenError as exc:
        raise InvalidTokenError(f"Invalid access token: {exc}") from exc

    return dict(decoded)


# 内部上下文默认有效期：服务间逐请求现签，短过期即可；
# 旧格式无 exp 永不过期，验签一律拒绝，避免浏览器等处泄漏的
# 历史签名上下文被无限期重放。
INTERNAL_CONTEXT_TTL_SECONDS = 300
_INTERNAL_CONTEXT_CLOCK_SKEW_SECONDS = 60


def sign_internal_context(
    ctx: TenantContext,
    secret: str,
    *,
    ttl_seconds: int = INTERNAL_CONTEXT_TTL_SECONDS,
) -> str:
    """把 TenantContext 装入带 iat/exp 的信封并 HMAC-SHA256 签名。

    仅供可信服务间逐请求传播；不得下发浏览器。ttl_seconds 可为
    负数以便测试过期路径，生产调用应使用默认短有效期。
    """
    if not secret:
        raise ValueError("Signing secret must not be empty.")
    now = int(time.time())
    envelope = {"ctx": ctx.model_dump(mode="json"), "iat": now, "exp": now + ttl_seconds}
    payload_bytes = json.dumps(envelope, separators=(",", ":"), sort_keys=True).encode("utf-8")
    payload_b64 = _b64url_encode(payload_bytes)
    sig = hmac.new(secret.encode("utf-8"), payload_b64.encode("ascii"), hashlib.sha256).digest()
    sig_b64 = _b64url_encode(sig)
    return f"{payload_b64}.{sig_b64}"


def verify_internal_context(header_val: str, secret: str) -> TenantContext:
    """校验 HMAC 签名与 iat/exp，返回信封内的 TenantContext。

    无 exp 的旧格式、已过期、iat 超前时钟偏差窗口的上下文一律拒绝。
    """
    if not header_val or "." not in header_val:
        raise ContextSignatureError("Malformed internal context header.")
    if not secret:
        raise ContextSignatureError("Verification secret must not be empty.")

    parts = header_val.split(".")
    if len(parts) != 2:
        raise ContextSignatureError("Invalid internal context header format.")

    payload_b64, sig_b64 = parts
    expected_sig = hmac.new(
        secret.encode("utf-8"),
        payload_b64.encode("ascii"),
        hashlib.sha256,
    ).digest()

    try:
        provided_sig = _b64url_decode(sig_b64)
    except Exception as exc:
        raise ContextSignatureError("Invalid signature encoding in internal context header.") from exc

    if not hmac.compare_digest(expected_sig, provided_sig):
        raise ContextSignatureError("Internal context signature mismatch (possible tampering).")

    try:
        envelope = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
        iat = int(envelope["iat"])
        exp = int(envelope["exp"])
        ctx = TenantContext.model_validate(envelope["ctx"])
    except Exception as exc:
        raise ContextSignatureError(f"Invalid TenantContext payload: {exc}") from exc
    now = int(time.time())
    if exp <= now:
        raise ContextSignatureError("Internal context has expired.")
    if iat > now + _INTERNAL_CONTEXT_CLOCK_SKEW_SECONDS:
        raise ContextSignatureError("Internal context issued in the future.")
    return ctx


def _derive_aes_key(key: bytes | str) -> bytes:
    if isinstance(key, bytes):
        if len(key) in (16, 24, 32):
            return key
        return hashlib.sha256(key).digest()
    return hashlib.sha256(key.encode("utf-8")).digest()


def encrypt_field(plaintext: str, key: bytes | str) -> str:
    """Encrypt a sensitive field value using AES-256-GCM with a random 96-bit nonce."""
    aes_key = _derive_aes_key(key)
    nonce = os.urandom(12)
    ct = AESGCM(aes_key).encrypt(nonce, plaintext.encode("utf-8"), None)
    return "v1:" + _b64url_encode(nonce + ct)


def decrypt_field(ciphertext: str, key: bytes | str) -> str:
    """Decrypt an AES-GCM encrypted field value produced by encrypt_field."""
    if not ciphertext.startswith("v1:"):
        raise TokenError("Unsupported or malformed encrypted field format.")
    raw = _b64url_decode(ciphertext[3:])
    if len(raw) < 12 + 16:
        raise TokenError("Encrypted payload too short.")
    nonce, ct = raw[:12], raw[12:]
    aes_key = _derive_aes_key(key)
    try:
        pt = AESGCM(aes_key).decrypt(nonce, ct, None)
    except InvalidTag as exc:
        raise TokenError("Field decryption failed (wrong key or tampered ciphertext).") from exc
    return pt.decode("utf-8")


def blind_index_hmac(value: str, secret: str | bytes, *, normalize: bool = True) -> str:
    """Compute a deterministic hex HMAC-SHA256 blind index for searching encrypted PII fields."""
    secret_bytes = secret if isinstance(secret, bytes) else secret.encode("utf-8")
    normalized = value.strip().lower() if normalize else value
    return hmac.new(secret_bytes, normalized.encode("utf-8"), hashlib.sha256).hexdigest()
