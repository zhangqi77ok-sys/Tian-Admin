"""Open Platform Auth: AK/SK HMAC-SHA256 anti-replay signing, IP allowlist, Scopes, & OAuth2."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time
import uuid
from collections import OrderedDict
from datetime import UTC, datetime
from typing import Any

import jwt
from pydantic import BaseModel, ConfigDict, Field
from tian_auth_sdk.context import ActorType, TenantContext


class OpenApiAuthError(PermissionError):
    """Raised when third-party OpenAPI authentication or authorization fails."""

    def __init__(self, reason: str, *, status_code: int = 401, code: str = "OPENAPI_AUTH_FAILED") -> None:
        super().__init__(reason)
        self.reason = reason
        self.status_code = status_code
        self.code = code


class OpenAppRecord(BaseModel):
    """Registered third-party application bound to a tenant with scoped capabilities."""

    model_config = ConfigDict(frozen=True)

    app_key: str
    name: str
    tenant_id: str
    root_tenant_id: str
    allowed_scopes: list[str] = Field(default_factory=list)
    ip_whitelist: list[str] = Field(default_factory=list)
    rate_limit_rpm: int = 600
    status: str = "ACTIVE"  # ACTIVE | DISABLED | REVOKED
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


def compute_openapi_signature(
    *,
    app_secret: str,
    method: str,
    path: str,
    timestamp: str,
    nonce: str,
    body: bytes = b"",
) -> str:
    """Compute canonical HMAC-SHA256 signature for S2S OpenAPI requests."""
    body_sha = hashlib.sha256(body).hexdigest()
    canonical = f"{method.upper()}\n{path}\n{timestamp}\n{nonce}\n{body_sha}"
    return hmac.new(app_secret.encode("utf-8"), canonical.encode("utf-8"), hashlib.sha256).hexdigest()


class OpenAppRegistry:
    """开放应用注册表：AK/SK HMAC 防重放与 OAuth2 client_credentials。

    oauth_jwt_secret 无公开默认值：未注入时生成进程内随机密钥
    （令牌重启即失效、多实例不互认），真实部署应由调用方注入
    强随机密钥。绝不能回退到仓库公开的开发密钥。
    """

    def __init__(
        self,
        *,
        oauth_jwt_secret: str = "",
        replay_window_seconds: int = 300,
    ) -> None:
        self._oauth_jwt_secret = oauth_jwt_secret or secrets.token_urlsafe(32)
        self._replay_window = replay_window_seconds
        self._apps: dict[str, OpenAppRecord] = {}
        self._secrets: dict[str, str] = {}
        self._used_nonces: OrderedDict[str, float] = OrderedDict()

    def create_app(
        self,
        *,
        name: str,
        tenant_id: str,
        root_tenant_id: str | None = None,
        allowed_scopes: list[str] | None = None,
        ip_whitelist: list[str] | None = None,
        rate_limit_rpm: int = 600,
    ) -> tuple[OpenAppRecord, str]:
        """Register a new third-party app and return (record, one_time_plaintext_secret)."""
        app_key = f"ak_{secrets.token_hex(12)}"
        app_secret = f"sk_{secrets.token_hex(24)}"
        rec = OpenAppRecord(
            app_key=app_key,
            name=name.strip(),
            tenant_id=tenant_id,
            root_tenant_id=root_tenant_id or tenant_id,
            allowed_scopes=list(allowed_scopes or []),
            ip_whitelist=list(ip_whitelist or []),
            rate_limit_rpm=rate_limit_rpm,
            status="ACTIVE",
        )
        self._apps[app_key] = rec
        self._secrets[app_key] = app_secret
        return rec, app_secret

    def rotate_secret(self, app_key: str) -> str:
        if app_key not in self._apps:
            raise KeyError(f"OpenApp {app_key!r} not found.")
        new_secret = f"sk_{secrets.token_hex(24)}"
        self._secrets[app_key] = new_secret
        return new_secret

    def set_status(self, app_key: str, status: str) -> OpenAppRecord:
        rec = self._apps.get(app_key)
        if rec is None:
            raise KeyError(f"OpenApp {app_key!r} not found.")
        normalized = status.upper().strip()
        if normalized not in {"ACTIVE", "DISABLED", "REVOKED"}:
            raise ValueError(f"Invalid OpenApp status: {status!r}")
        updated = rec.model_copy(update={"status": normalized})
        self._apps[app_key] = updated
        return updated

    def delete_app(self, app_key: str) -> bool:
        self._secrets.pop(app_key, None)
        return self._apps.pop(app_key, None) is not None

    def list_apps(self, *, tenant_id: str | None = None) -> list[OpenAppRecord]:
        items = list(self._apps.values())
        if tenant_id:
            items = [a for a in items if a.tenant_id == tenant_id]
        return sorted(items, key=lambda a: a.created_at, reverse=True)

    def _check_nonce(self, app_key: str, nonce: str) -> None:
        now = time.time()
        # Evict expired nonces
        while self._used_nonces:
            oldest_k, exp = next(iter(self._used_nonces.items()))
            if exp <= now:
                self._used_nonces.popitem(last=False)
            else:
                break
        nk = f"{app_key}:{nonce}"
        if nk in self._used_nonces:
            raise OpenApiAuthError("Replayed X-Nonce detected.", status_code=401, code="NONCE_REPLAYED")
        self._used_nonces[nk] = now + self._replay_window
        if len(self._used_nonces) > 100_000:
            self._used_nonces.popitem(last=False)

    def verify_hmac_request(
        self,
        *,
        app_key: str,
        timestamp: str,
        nonce: str,
        signature: str,
        method: str,
        path: str,
        body: bytes = b"",
        client_ip: str | None = None,
        required_scope: str | None = None,
    ) -> tuple[OpenAppRecord, TenantContext]:
        """Verify S2S AK/SK HMAC-SHA256 request, enforce anti-replay/IP/Scope, & build TenantContext."""
        app = self._apps.get(app_key)
        secret = self._secrets.get(app_key)
        if app is None or secret is None:
            raise OpenApiAuthError("Unknown X-App-Key.", status_code=401, code="INVALID_APP_KEY")
        if app.status != "ACTIVE":
            raise OpenApiAuthError(f"OpenApp is {app.status}.", status_code=403, code="APP_DISABLED")

        # Timestamp replay window check (±300s)
        try:
            ts_int = int(timestamp)
        except ValueError as exc:
            raise OpenApiAuthError("Invalid X-Timestamp.", status_code=401, code="INVALID_TIMESTAMP") from exc
        if abs(int(time.time()) - ts_int) > self._replay_window:
            raise OpenApiAuthError(
                "X-Timestamp outside allowed replay window.", status_code=401, code="TIMESTAMP_EXPIRED"
            )

        if not nonce or len(nonce) > 128:
            raise OpenApiAuthError("Missing or invalid X-Nonce.", status_code=401, code="INVALID_NONCE")

        expected = compute_openapi_signature(
            app_secret=secret,
            method=method,
            path=path,
            timestamp=timestamp,
            nonce=nonce,
            body=body,
        )
        if not hmac.compare_digest(expected, signature.strip().lower()):
            raise OpenApiAuthError("Invalid X-Signature.", status_code=401, code="INVALID_SIGNATURE")

        self._check_nonce(app_key, nonce)

        if app.ip_whitelist and client_ip and client_ip not in app.ip_whitelist:
            raise OpenApiAuthError(
                f"Client IP {client_ip} not in app whitelist.", status_code=403, code="IP_NOT_ALLOWED"
            )

        if required_scope and required_scope not in app.allowed_scopes and "*" not in app.allowed_scopes:
            raise OpenApiAuthError(
                f"Missing required scope {required_scope!r}.", status_code=403, code="SCOPE_DENIED"
            )

        ctx = TenantContext(
            user_id=f"app:{app.app_key}",
            actor_tenant_id=app.tenant_id,
            effective_tenant_id=app.tenant_id,
            root_tenant_id=app.root_tenant_id,
            effective_tenant_path=f"/{app.root_tenant_id}/{app.tenant_id}/"
            if app.root_tenant_id != app.tenant_id
            else f"/{app.root_tenant_id}/",
            db_shard_key="default",
            perm_version=1,
            trace_id=uuid.uuid4().hex,
            actor_type=ActorType.SYSTEM,
        )
        return app, ctx

    def issue_oauth_token(
        self,
        *,
        app_key: str,
        app_secret: str,
        requested_scopes: list[str] | None = None,
        ttl_seconds: int = 7200,
    ) -> dict[str, Any]:
        """OAuth2 client_credentials token issuance bound to app's tenant & allowed_scopes."""
        app = self._apps.get(app_key)
        secret = self._secrets.get(app_key)
        if app is None or secret is None or not hmac.compare_digest(secret, app_secret):
            raise OpenApiAuthError("Invalid client credentials.", status_code=401, code="INVALID_CLIENT")
        if app.status != "ACTIVE":
            raise OpenApiAuthError(f"OpenApp is {app.status}.", status_code=403, code="APP_DISABLED")

        granted = list(app.allowed_scopes)
        if requested_scopes:
            granted = [s for s in requested_scopes if s in app.allowed_scopes or "*" in app.allowed_scopes]

        now = int(time.time())
        token = jwt.encode(
            {
                "sub": f"app:{app.app_key}",
                "app_key": app.app_key,
                "tenant_id": app.tenant_id,
                "root_tenant_id": app.root_tenant_id,
                "scopes": granted,
                "iat": now,
                "exp": now + ttl_seconds,
                "iss": "tian-open-platform",
            },
            self._oauth_jwt_secret,
            algorithm="HS256",
        )
        return {
            "access_token": token,
            "token_type": "Bearer",
            "expires_in": ttl_seconds,
            "scope": " ".join(granted),
            "tenant_id": app.tenant_id,
        }

    def verify_oauth_token(self, token: str, *, required_scope: str | None = None) -> dict[str, Any]:
        try:
            claims = jwt.decode(
                token,
                self._oauth_jwt_secret,
                algorithms=["HS256"],
                issuer="tian-open-platform",
            )
        except jwt.InvalidTokenError as exc:
            raise OpenApiAuthError(f"Invalid OpenAPI Bearer token: {exc}", status_code=401) from exc
        scopes = set(claims.get("scopes") or [])
        if required_scope and required_scope not in scopes and "*" not in scopes:
            raise OpenApiAuthError(
                f"Missing required scope {required_scope!r}.", status_code=403, code="SCOPE_DENIED"
            )
        return dict(claims)
