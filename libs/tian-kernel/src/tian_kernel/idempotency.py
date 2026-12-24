"""HTTP Idempotency-Key middleware & bounded TTL store (IETF / Stripe semantics)."""

from __future__ import annotations

import hashlib
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
from tian_auth_sdk.context import get_tenant_context

IDEMPOTENCY_KEY_HEADER = "Idempotency-Key"
IDEMPOTENCY_REPLAYED_HEADER = "X-Idempotency-Replayed"
MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


@dataclass
class IdempotencyRecord:
    """Stored state for a scoped Idempotency-Key."""

    status: str  # IN_PROGRESS | COMPLETED
    request_hash: str
    expires_at: float
    status_code: int = 200
    media_type: str = "application/json"
    body: bytes = b""


@runtime_checkable
class IdempotencyStore(Protocol):
    """Abstract store (InMemory for zero-Docker/tests, Valkey/Redis for multi-replica prod)."""

    def try_acquire(
        self, key: str, request_hash: str, ttl_seconds: float
    ) -> tuple[bool, IdempotencyRecord | None]: ...

    def complete(
        self,
        key: str,
        request_hash: str,
        *,
        status_code: int,
        media_type: str,
        body: bytes,
        ttl_seconds: float,
    ) -> None: ...

    def release(self, key: str) -> None: ...


class InMemoryIdempotencyStore:
    """Bounded LRU + TTL in-memory IdempotencyStore safe against unbounded memory growth."""

    def __init__(self, *, max_entries: int = 20_000) -> None:
        self._max_entries = max_entries
        self._entries: OrderedDict[str, IdempotencyRecord] = OrderedDict()

    def _evict_if_expired(self, key: str, now: float) -> IdempotencyRecord | None:
        rec = self._entries.get(key)
        if rec is None:
            return None
        if rec.expires_at <= now:
            self._entries.pop(key, None)
            return None
        self._entries.move_to_end(key)
        return rec

    def try_acquire(
        self, key: str, request_hash: str, ttl_seconds: float
    ) -> tuple[bool, IdempotencyRecord | None]:
        now = time.monotonic()
        existing = self._evict_if_expired(key, now)
        if existing is not None:
            return False, existing
        self._entries[key] = IdempotencyRecord(
            status="IN_PROGRESS",
            request_hash=request_hash,
            expires_at=now + ttl_seconds,
        )
        if len(self._entries) > self._max_entries:
            self._entries.popitem(last=False)
        return True, None

    def complete(
        self,
        key: str,
        request_hash: str,
        *,
        status_code: int,
        media_type: str,
        body: bytes,
        ttl_seconds: float,
    ) -> None:
        now = time.monotonic()
        self._entries[key] = IdempotencyRecord(
            status="COMPLETED",
            request_hash=request_hash,
            expires_at=now + ttl_seconds,
            status_code=status_code,
            media_type=media_type,
            body=body,
        )
        self._entries.move_to_end(key)
        if len(self._entries) > self._max_entries:
            self._entries.popitem(last=False)

    def release(self, key: str) -> None:
        self._entries.pop(key, None)


def attach_idempotency_middleware(
    app: FastAPI,
    *,
    store: IdempotencyStore | None = None,
    lock_ttl_seconds: float = 60.0,
    result_ttl_seconds: float = 86_400.0,
) -> IdempotencyStore:
    """Attach Idempotency-Key enforcement middleware for mutating HTTP requests."""
    idem_store: IdempotencyStore = store or InMemoryIdempotencyStore()
    app.state.idempotency_store = idem_store

    @app.middleware("http")
    async def _idempotency_middleware(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        if request.method.upper() not in MUTATING_METHODS:
            return await call_next(request)

        raw_key = request.headers.get(IDEMPOTENCY_KEY_HEADER)
        if not raw_key:
            return await call_next(request)

        idem_key = raw_key.strip()
        if not idem_key or len(idem_key) > 128:
            return JSONResponse(
                status_code=400,
                content={
                    "detail": "Invalid Idempotency-Key header (must be 1..128 chars).",
                    "code": "INVALID_IDEMPOTENCY_KEY",
                },
            )

        body_bytes = await request.body()
        req_hash = hashlib.sha256(body_bytes).hexdigest()

        # Tenant & actor scoping prevents any cross-tenant key collision
        ctx = get_tenant_context()
        tenant_scope = (
            ctx.effective_tenant_id
            if ctx is not None
            else request.headers.get("X-Tenant-Id") or request.query_params.get("tenant_id") or "global"
        )
        actor_scope = ctx.user_id if ctx is not None else request.headers.get("X-Actor-Id") or "anon"
        scoped_key = (
            f"idem:{tenant_scope}:{actor_scope}:{request.method.upper()}:{request.url.path}:{idem_key}"
        )

        acquired, existing = idem_store.try_acquire(scoped_key, req_hash, lock_ttl_seconds)
        if not acquired and existing is not None:
            if existing.request_hash != req_hash:
                return JSONResponse(
                    status_code=422,
                    content={
                        "detail": "Idempotency-Key was reused with a different request payload.",
                        "code": "IDEMPOTENCY_KEY_PAYLOAD_MISMATCH",
                    },
                )
            if existing.status == "IN_PROGRESS":
                return JSONResponse(
                    status_code=409,
                    headers={"Retry-After": "1"},
                    content={
                        "detail": "A request with this Idempotency-Key is currently in progress.",
                        "code": "IDEMPOTENCY_IN_PROGRESS",
                    },
                )
            return Response(
                content=existing.body,
                status_code=existing.status_code,
                media_type=existing.media_type,
                headers={IDEMPOTENCY_REPLAYED_HEADER: "true"},
            )

        try:
            response = await call_next(request)
        except Exception:
            idem_store.release(scoped_key)
            raise

        if response.status_code >= 500:
            idem_store.release(scoped_key)
            return response

        resp_body = b""
        async for chunk in response.body_iterator:  # type: ignore[attr-defined]
            resp_body += chunk if isinstance(chunk, bytes) else chunk.encode("utf-8")

        media_type = (
            response.media_type or response.headers.get("content-type", "application/json").split(";")[0]
        )
        idem_store.complete(
            scoped_key,
            req_hash,
            status_code=response.status_code,
            media_type=media_type,
            body=resp_body,
            ttl_seconds=result_ttl_seconds,
        )

        out_headers = dict(response.headers)
        out_headers.pop("content-length", None)
        out_headers[IDEMPOTENCY_REPLAYED_HEADER] = "false"
        return Response(
            content=resp_body,
            status_code=response.status_code,
            headers=out_headers,
            media_type=media_type,
        )

    return idem_store
