"""Lightweight async HTTP service client: httpx + stamina + HMAC TenantContext + traceparent."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar

import httpx
import stamina
from pydantic import BaseModel
from tian_auth_sdk.context import get_tenant_context
from tian_auth_sdk.contracts import CompiledAuthzSnapshot
from tian_auth_sdk.pep import INTERNAL_CONTEXT_HEADER
from tian_auth_sdk.telemetry import SpanKind, inject_trace_headers, start_span
from tian_auth_sdk.token import sign_internal_context

TResp = TypeVar("TResp", bound=BaseModel)


class ServiceCallError(RuntimeError):
    """Raised when a remote microservice call fails with a non-2xx status."""

    def __init__(self, service_name: str, status_code: int, detail: str) -> None:
        super().__init__(f"[{service_name}] HTTP {status_code}: {detail}")
        self.service_name = service_name
        self.status_code = status_code
        self.detail = detail


class BaseServiceClient:
    """Thin async RPC client with X-Internal-Context, traceparent, and stamina retries."""

    def __init__(
        self,
        service_name: str,
        base_url: str,
        *,
        internal_auth_secret: str = "dev-internal-context-hmac-secret-32bytes",
        timeout_seconds: float = 5.0,
        max_retries: int = 3,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.service_name = service_name
        self.base_url = base_url.rstrip("/")
        self._internal_auth_secret = internal_auth_secret
        self._max_retries = max_retries
        self._client = httpx.AsyncClient(
            base_url=self.base_url,
            timeout=timeout_seconds,
            transport=transport,
        )

    def _build_headers(self, extra_headers: Mapping[str, str] | None = None) -> dict[str, str]:
        headers = inject_trace_headers(extra_headers)
        ctx = get_tenant_context()
        if ctx is not None and self._internal_auth_secret:
            headers[INTERNAL_CONTEXT_HEADER] = sign_internal_context(ctx, self._internal_auth_secret)
        return headers

    async def request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: Any = None,
        headers: Mapping[str, str] | None = None,
        idempotent: bool | None = None,
        idempotency_key: str | None = None,
    ) -> httpx.Response:
        verb = method.upper()
        allow_retry = (
            idempotent
            if idempotent is not None
            else (verb in {"GET", "HEAD", "OPTIONS"} or bool(idempotency_key))
        )
        req_headers = self._build_headers(headers)
        if idempotency_key:
            req_headers["Idempotency-Key"] = idempotency_key

        async def _send_once() -> httpx.Response:
            resp = await self._client.request(verb, path, params=params, json=json_body, headers=req_headers)
            if resp.status_code >= 500:
                resp.raise_for_status()
            return resp

        async with start_span(
            f"http.client:{self.service_name} {verb} {path}",
            service_name=self.service_name,
            kind=SpanKind.CLIENT,
            attributes={"http.method": verb, "http.target": path, "peer.service": self.service_name},
        ):
            if allow_retry and self._max_retries > 1:
                async for attempt in stamina.retry_context(
                    on=(httpx.TransportError, httpx.HTTPStatusError),
                    attempts=self._max_retries,
                    wait_initial=0.05,
                    wait_max=1.0,
                ):
                    with attempt:
                        resp = await _send_once()
            else:
                try:
                    resp = await _send_once()
                except httpx.HTTPStatusError as exc:
                    raise ServiceCallError(
                        self.service_name, exc.response.status_code, exc.response.text
                    ) from exc

        if resp.status_code >= 400:
            raise ServiceCallError(self.service_name, resp.status_code, resp.text)
        return resp

    async def get_json(self, path: str, *, params: dict[str, Any] | None = None) -> Any:
        resp = await self.request("GET", path, params=params, idempotent=True)
        return resp.json()

    async def get_model(
        self, path: str, model_cls: type[TResp], *, params: dict[str, Any] | None = None
    ) -> TResp:
        data = await self.get_json(path, params=params)
        return model_cls.model_validate(data)

    async def post_json(
        self,
        path: str,
        *,
        json_body: Any = None,
        idempotent: bool | None = None,
        idempotency_key: str | None = None,
    ) -> Any:
        resp = await self.request(
            "POST",
            path,
            json_body=json_body,
            idempotent=idempotent,
            idempotency_key=idempotency_key,
        )
        return resp.json()

    async def close(self) -> None:
        await self._client.aclose()


class IamInternalClient(BaseServiceClient):
    """Typed internal client for calling iam-service control-plane endpoints."""

    def __init__(
        self,
        base_url: str = "http://iam-service:8001",
        *,
        internal_auth_secret: str = "dev-internal-context-hmac-secret-32bytes",
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        super().__init__(
            "iam-service",
            base_url,
            internal_auth_secret=internal_auth_secret,
            transport=transport,
        )

    async def get_authz_snapshot(self, user_id: str, effective_tenant_id: str) -> CompiledAuthzSnapshot:
        return await self.get_model(
            "/internal/v1/authz/snapshot",
            CompiledAuthzSnapshot,
            params={"user_id": user_id, "target_tenant_id": effective_tenant_id},
        )

    async def get_tenant_routing(self, tenant_id: str) -> dict[str, Any]:
        return await self.get_json(f"/internal/v1/tenants/{tenant_id}/routing")


class HttpSnapshotProvider:
    """Implements tian_auth_sdk.pep.SnapshotProvider over HTTP using IamInternalClient."""

    def __init__(self, iam_client: IamInternalClient) -> None:
        self._iam_client = iam_client

    async def get_snapshot(
        self,
        user_id: str,
        effective_tenant_id: str,
        *,
        expected_perm_version: int | None = None,
    ) -> CompiledAuthzSnapshot:
        return await self._iam_client.get_authz_snapshot(user_id, effective_tenant_id)
