"""Real-time distributed JWT revocation (jti blocklist + perm_version watermark) backed by Valkey."""

from __future__ import annotations

import os
import time
from typing import Any


class RevocationStore:
    """Checks and records revoked JWTs (`jti`) and minimum required `perm_version` per user/tenant.

    Uses Valkey/Redis when `VALKEY_URL` is configured, with a lightweight in-process fallback
    for unit tests and resilience if Valkey is temporarily unreachable.
    """

    def __init__(self, valkey_url: str | None = None) -> None:
        resolved = valkey_url if valkey_url is not None else os.getenv("VALKEY_URL", "").strip()
        self._valkey_url = resolved
        self._redis: Any = None
        if resolved:
            try:
                import redis.asyncio as aioredis

                self._redis = aioredis.from_url(resolved, decode_responses=True, socket_connect_timeout=1.0)
            except Exception:
                self._redis = None
        # Local fallback / L1 store: jti -> expire_monotonic, (root_tid, uid) -> min_perm_version
        self._local_jti: dict[str, float] = {}
        self._local_perm_ver: dict[tuple[str, str], int] = {}

    async def revoke_jti(self, jti: str, ttl_seconds: int = 86400) -> None:
        if not jti:
            return
        ttl = max(60, int(ttl_seconds))
        self._local_jti[jti] = time.monotonic() + ttl
        if self._redis is not None:
            try:
                await self._redis.set(f"tian:revoked:jti:{jti}", "1", ex=ttl)
            except Exception:
                pass

    async def set_min_perm_version(self, user_id: str, root_tenant_id: str, perm_version: int) -> None:
        if not user_id or not root_tenant_id:
            return
        ver = int(perm_version)
        self._local_perm_ver[(root_tenant_id, user_id)] = max(
            ver, self._local_perm_ver.get((root_tenant_id, user_id), 0)
        )
        if self._redis is not None:
            try:
                await self._redis.set(f"tian:permver:{root_tenant_id}:{user_id}", str(ver), ex=86400 * 7)
            except Exception:
                pass

    async def is_jti_revoked(self, jti: str | None) -> bool:
        if not jti:
            return False
        exp = self._local_jti.get(jti)
        if exp is not None:
            if time.monotonic() < exp:
                return True
            self._local_jti.pop(jti, None)
        if self._redis is not None:
            try:
                if await self._redis.exists(f"tian:revoked:jti:{jti}"):
                    self._local_jti[jti] = time.monotonic() + 60.0
                    return True
            except Exception:
                pass
        return False

    async def get_min_perm_version(self, user_id: str, root_tenant_id: str) -> int:
        local_ver = self._local_perm_ver.get((root_tenant_id, user_id), 0)
        if self._redis is not None:
            try:
                raw = await self._redis.get(f"tian:permver:{root_tenant_id}:{user_id}")
                if raw is not None:
                    val = int(raw)
                    if val > local_ver:
                        self._local_perm_ver[(root_tenant_id, user_id)] = val
                    return max(val, local_ver)
            except Exception:
                pass
        return local_ver

    async def is_token_revoked(self, claims: dict[str, Any]) -> tuple[bool, str]:
        jti = claims.get("jti")
        if jti and await self.is_jti_revoked(str(jti)):
            return True, "Access token has been revoked."
        user_id = str(claims.get("user_id") or claims.get("sub") or "")
        root_tid = str(claims.get("root_tenant_id") or claims.get("effective_tenant_id") or "")
        token_ver = int(claims.get("perm_version") or 1)
        if user_id and root_tid:
            min_ver = await self.get_min_perm_version(user_id, root_tid)
            if min_ver > token_ver:
                return True, f"Token perm_version ({token_ver}) is stale (current >= {min_ver}); please re-authenticate."
        return False, ""


_DEFAULT_REVOCATION_STORE: RevocationStore | None = None


def get_revocation_store() -> RevocationStore:
    global _DEFAULT_REVOCATION_STORE
    if _DEFAULT_REVOCATION_STORE is None:
        _DEFAULT_REVOCATION_STORE = RevocationStore()
    return _DEFAULT_REVOCATION_STORE
