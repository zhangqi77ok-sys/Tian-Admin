"""Distributed tracing primitives, W3C traceparent propagation, ASGI middleware, and SQL tracing."""

from __future__ import annotations

import json
import logging
import os
import queue
import re
import threading
import time
import urllib.request
import uuid
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Mapping, Sequence
from contextvars import ContextVar, Token
from enum import StrEnum
from types import TracebackType
from typing import Any, Protocol, runtime_checkable
from weakref import WeakSet

from pydantic import BaseModel, Field
from sqlalchemy import event
from sqlalchemy.engine import Connection, Engine, ExceptionContext

from tian_auth_sdk.context import (
    ActorType,
    TenantContext,
    get_tenant_context,
    set_trace_context_hook,
)
from tian_auth_sdk.token import sign_internal_context

TRACEPARENT_HEADER = "traceparent"
TRACE_ID_HEADER = "X-Trace-Id"
SPAN_ID_HEADER = "X-Span-Id"
PARENT_SPAN_ID_HEADER = "X-Parent-Span-Id"

_logger = logging.getLogger("tian_auth_sdk.telemetry")

_TRACEPARENT_RE = re.compile(r"^[0-9a-f]{2}-([0-9a-f]{32})-([0-9a-f]{16})-([0-9a-f]{2})$")
_HEX32_RE = re.compile(r"^[0-9a-f]{32}$")
_HEX16_RE = re.compile(r"^[0-9a-f]{16}$")
_WHITESPACE_RE = re.compile(r"\s+")


class SpanKind(StrEnum):
    """Categorization of a distributed tracing span."""

    SERVER = "SERVER"
    CLIENT = "CLIENT"
    DB = "DB"
    CACHE = "CACHE"
    INTERNAL = "INTERNAL"
    EVENT = "EVENT"


class SpanStatus(StrEnum):
    """Execution outcome of a span."""

    OK = "OK"
    ERROR = "ERROR"


class SpanRecord(BaseModel):
    """Immutable distributed tracing span record."""

    trace_id: str
    span_id: str
    parent_span_id: str | None = None
    service_name: str
    operation: str
    kind: SpanKind = SpanKind.INTERNAL
    status: SpanStatus = SpanStatus.OK
    start_time_ms: float
    end_time_ms: float
    duration_ms: float
    tenant_id: str | None = None
    root_tenant_id: str | None = None
    user_id: str | None = None
    db_shard_key: str | None = None
    http_method: str | None = None
    http_path: str | None = None
    http_status: int | None = None
    error_type: str | None = None
    error_message: str | None = None
    attributes: dict[str, Any] = Field(default_factory=dict)


@runtime_checkable
class TraceExporter(Protocol):
    """Synchronous non-blocking exporter interface for completed SpanRecords."""

    def export(self, span: SpanRecord) -> None: ...


_current_trace_id: ContextVar[str | None] = ContextVar("ehs_trace_id", default=None)
_current_span_id: ContextVar[str | None] = ContextVar("ehs_span_id", default=None)
_request_trace_meta: ContextVar[dict[str, Any] | None] = ContextVar("ehs_trace_meta", default=None)

_global_exporter: TraceExporter | None = None


def _record_tenant_meta(ctx: TenantContext) -> None:
    bag = _request_trace_meta.get()
    if bag is not None:
        bag["tenant_id"] = ctx.effective_tenant_id
        bag["root_tenant_id"] = ctx.root_tenant_id
        bag["user_id"] = ctx.user_id
        bag["db_shard_key"] = ctx.db_shard_key


set_trace_context_hook(_record_tenant_meta)


def set_global_trace_exporter(exporter: TraceExporter | None) -> None:
    """Register the process-wide default TraceExporter."""
    global _global_exporter
    _global_exporter = exporter


def get_global_trace_exporter() -> TraceExporter | None:
    """Return the process-wide default TraceExporter, or None."""
    return _global_exporter


def generate_trace_id() -> str:
    """Generate a W3C-compatible 32-char lowercase hex trace ID."""
    return uuid.uuid4().hex


def generate_span_id() -> str:
    """Generate a W3C-compatible 16-char lowercase hex span ID."""
    return os.urandom(8).hex()


def parse_traceparent(header_val: str | None) -> tuple[str, str] | None:
    """Parse a W3C `traceparent` header into `(trace_id, parent_span_id)`, or None if invalid."""
    if not header_val:
        return None
    match = _TRACEPARENT_RE.match(header_val.strip().lower())
    if not match:
        return None
    trace_id, parent_span_id, _flags = match.groups()
    if trace_id == "0" * 32 or parent_span_id == "0" * 16:
        return None
    return trace_id, parent_span_id


def _normalize_hex(raw: str, length: int) -> str:
    cleaned = raw.strip().lower().replace("-", "")
    if len(cleaned) == length and all(c in "0123456789abcdef" for c in cleaned):
        return cleaned
    if length == 32:
        return uuid.uuid5(uuid.NAMESPACE_OID, raw).hex
    return uuid.uuid5(uuid.NAMESPACE_OID, raw).hex[:16]


def format_traceparent(trace_id: str, span_id: str, *, sampled: bool = True) -> str:
    """Format a W3C `traceparent` header (`00-{32hex}-{16hex}-{flags}`)."""
    tid = trace_id if _HEX32_RE.match(trace_id) else _normalize_hex(trace_id, 32)
    sid = span_id if _HEX16_RE.match(span_id) else _normalize_hex(span_id, 16)
    flags = "01" if sampled else "00"
    return f"00-{tid}-{sid}-{flags}"


def get_current_trace_id() -> str | None:
    """Return the active trace_id in the current async task, falling back to TenantContext.trace_id."""
    tid = _current_trace_id.get()
    if tid:
        return tid
    ctx = get_tenant_context()
    return ctx.trace_id if ctx is not None and ctx.trace_id else None


def get_current_span_id() -> str | None:
    """Return the active span_id in the current async task, or None."""
    return _current_span_id.get()


def inject_trace_headers(
    headers: Mapping[str, str] | None = None,
    *,
    trace_id: str | None = None,
    span_id: str | None = None,
) -> dict[str, str]:
    """Return a header dictionary with W3C `traceparent` and `X-Trace-Id`/`X-Parent-Span-Id` injected."""
    out = dict(headers) if headers else {}
    tid = trace_id or get_current_trace_id()
    sid = span_id or get_current_span_id()

    if tid:
        out[TRACE_ID_HEADER] = tid
        if sid:
            out[SPAN_ID_HEADER] = sid
            out[PARENT_SPAN_ID_HEADER] = sid
            out[TRACEPARENT_HEADER] = format_traceparent(tid, sid)
    return out


def _select_root_cause_span(spans: list[SpanRecord]) -> SpanRecord | None:
    error_spans = [s for s in spans if s.status == SpanStatus.ERROR]
    if not error_spans:
        return None

    error_ids = {s.span_id for s in error_spans}
    parent_ids_with_error_children = {
        s.parent_span_id for s in error_spans if s.parent_span_id in error_ids
    }
    leaf_errors = [s for s in error_spans if s.span_id not in parent_ids_with_error_children]
    candidates = leaf_errors or error_spans
    candidates.sort(key=lambda s: s.start_time_ms)
    return candidates[0]


def _build_trace_waterfall(trace_id: str, raw_spans: list[SpanRecord]) -> dict[str, Any]:
    spans = sorted(raw_spans, key=lambda s: (s.start_time_ms, s.end_time_ms))
    start_ms = min(s.start_time_ms for s in spans)
    end_ms = max(s.end_time_ms for s in spans)
    total_duration_ms = round(max(0.0, end_ms - start_ms), 3)

    services: list[str] = []
    shards: list[str] = []
    for s in spans:
        if s.service_name and s.service_name not in services:
            services.append(s.service_name)
        if s.db_shard_key and s.db_shard_key not in shards:
            shards.append(s.db_shard_key)

    root_cause = _select_root_cause_span(spans)
    overall_status = SpanStatus.ERROR if root_cause is not None else SpanStatus.OK

    return {
        "trace_id": trace_id,
        "start_time_ms": start_ms,
        "total_duration_ms": total_duration_ms,
        "status": overall_status.value,
        "services": services,
        "shards": shards,
        "span_count": len(spans),
        "root_cause_span": root_cause.model_dump(mode="json") if root_cause is not None else None,
        "spans": [s.model_dump(mode="json") for s in spans],
    }


class InMemoryTraceStore:
    """Thread-safe bounded in-memory trace collector and waterfall query store."""

    def __init__(self, *, max_traces: int = 2000) -> None:
        self._max_traces = max_traces
        self._lock = threading.RLock()
        self._traces: OrderedDict[str, list[SpanRecord]] = OrderedDict()

    def export(self, span: SpanRecord) -> None:
        """Record a single SpanRecord into the store."""
        with self._lock:
            spans = self._traces.get(span.trace_id)
            if spans is None:
                spans = []
                self._traces[span.trace_id] = spans
            else:
                self._traces.move_to_end(span.trace_id)

            # Deduplicate by span_id (update in place if re-ingested)
            for idx, existing in enumerate(spans):
                if existing.span_id == span.span_id:
                    spans[idx] = span
                    break
            else:
                spans.append(span)

            while len(self._traces) > self._max_traces:
                self._traces.popitem(last=False)

    def get_span(self, trace_id: str, span_id: str) -> SpanRecord | None:
        """按 trace_id + span_id 查已有 span，供上报端做覆盖保护。"""
        with self._lock:
            for existing in self._traces.get(trace_id, []):
                if existing.span_id == span_id:
                    return existing
        return None

    def ingest_batch(self, spans: Sequence[SpanRecord | Mapping[str, Any]]) -> int:
        """Validate and ingest a batch of SpanRecord objects or dicts."""
        count = 0
        for item in spans:
            record = item if isinstance(item, SpanRecord) else SpanRecord.model_validate(item)
            self.export(record)
            count += 1
        return count

    def get_trace(self, trace_id: str) -> dict[str, Any] | None:
        """Reconstruct a full trace waterfall for `trace_id`, or return None if unknown."""
        with self._lock:
            spans = self._traces.get(trace_id)
            if not spans:
                return None
            snapshot = list(spans)
        return _build_trace_waterfall(trace_id, snapshot)

    def list_traces(
        self,
        *,
        tenant_id: str | None = None,
        service_name: str | None = None,
        status: str | SpanStatus | None = None,
        min_duration_ms: float | None = None,
        trace_id: str | None = None,
        db_shard_key: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """List recent traces matching optional filters, sorted newest-first."""
        status_filter = None
        if status is not None:
            normalized_status = str(status).upper()
            if normalized_status in (SpanStatus.OK.value, SpanStatus.ERROR.value):
                status_filter = normalized_status

        with self._lock:
            entries = list(self._traces.items())

        results: list[dict[str, Any]] = []
        for tid, raw_spans in reversed(entries):
            if not raw_spans:
                continue
            if trace_id and trace_id.lower() not in tid.lower():
                continue

            waterfall = _build_trace_waterfall(tid, raw_spans)

            if status_filter and waterfall["status"] != status_filter:
                continue
            if service_name and service_name not in waterfall["services"]:
                continue
            if db_shard_key and db_shard_key not in waterfall["shards"]:
                continue
            if min_duration_ms is not None and waterfall["total_duration_ms"] < min_duration_ms:
                continue
            if tenant_id:
                tenant_match = any(
                    s.tenant_id == tenant_id or s.root_tenant_id == tenant_id for s in raw_spans
                )
                if not tenant_match:
                    continue

            root_span = next(
                (s for s in raw_spans if s.kind == SpanKind.SERVER),
                raw_spans[0],
            )
            resolved_tenant = next((s.tenant_id for s in raw_spans if s.tenant_id), None)
            resolved_root_tenant = next(
                (s.root_tenant_id for s in raw_spans if s.root_tenant_id),
                None,
            )
            resolved_user = next((s.user_id for s in raw_spans if s.user_id), None)

            results.append(
                {
                    "trace_id": tid,
                    "operation": root_span.operation,
                    "http_method": root_span.http_method,
                    "http_path": root_span.http_path,
                    "http_status": root_span.http_status,
                    "start_time_ms": waterfall["start_time_ms"],
                    "total_duration_ms": waterfall["total_duration_ms"],
                    "status": waterfall["status"],
                    "services": waterfall["services"],
                    "shards": waterfall["shards"],
                    "span_count": waterfall["span_count"],
                    "tenant_id": resolved_tenant,
                    "root_tenant_id": resolved_root_tenant,
                    "user_id": resolved_user,
                    "root_cause_span": waterfall["root_cause_span"],
                }
            )
            if len(results) >= limit:
                break

        return results

    def clear(self) -> None:
        """Clear all stored traces."""
        with self._lock:
            self._traces.clear()


class HttpTraceExporter:
    """Non-blocking background HTTP exporter posting spans to an IAM trace ingest endpoint."""

    def __init__(
        self,
        ingest_url: str,
        *,
        timeout_seconds: float = 1.5,
        max_queue_size: int = 4096,
        headers: Mapping[str, str] | None = None,
        trust_env: bool = False,
        internal_context_secret: str | None = None,
    ) -> None:
        self._ingest_url = ingest_url
        self._timeout_seconds = timeout_seconds
        self._headers = dict(headers) if headers else {}
        # 服务间上报凭据：逐批现签短过期 SYSTEM 上下文，
        # 静态 headers 里放签名会过期、放密钥更不可取。
        self._internal_context_secret = internal_context_secret
        self._opener = (
            urllib.request.build_opener()
            if trust_env
            else urllib.request.build_opener(urllib.request.ProxyHandler({}))
        )
        self._queue: queue.Queue[SpanRecord | None] = queue.Queue(maxsize=max_queue_size)
        self._closed = False
        self._worker = threading.Thread(
            target=self._run_worker,
            name="ehs-http-trace-exporter",
            daemon=True,
        )
        self._worker.start()

    def export(self, span: SpanRecord) -> None:
        """Enqueue a span for background HTTP delivery without blocking the caller."""
        if self._closed:
            return
        try:
            self._queue.put_nowait(span)
        except queue.Full:
            pass

    def _run_worker(self) -> None:
        while True:
            item = self._queue.get()
            if item is None:
                self._queue.task_done()
                break

            batch: list[SpanRecord] = [item]
            # Drain any immediately queued spans into one HTTP batch (up to 64)
            while len(batch) < 64:
                try:
                    nxt = self._queue.get_nowait()
                except queue.Empty:
                    break
                if nxt is None:
                    self._queue.task_done()
                    self._send_batch(batch)
                    for _ in batch:
                        self._queue.task_done()
                    return
                batch.append(nxt)

            self._send_batch(batch)
            for _ in batch:
                self._queue.task_done()

    def _send_batch(self, batch: list[SpanRecord]) -> None:
        payload = json.dumps(
            {"spans": [s.model_dump(mode="json") for s in batch]},
            separators=(",", ":"),
        ).encode("utf-8")
        req_headers = {"Content-Type": "application/json", **self._headers}
        if self._internal_context_secret:
            system_ctx = TenantContext(
                user_id="system",
                actor_tenant_id="platform",
                effective_tenant_id="platform",
                root_tenant_id="platform",
                effective_tenant_path="/platform/",
                db_shard_key="shard_01",
                perm_version=0,
                trace_id=batch[0].trace_id if batch else "",
                actor_type=ActorType.SYSTEM,
            )
            req_headers["X-Internal-Context"] = sign_internal_context(
                system_ctx, self._internal_context_secret
            )
        req = urllib.request.Request(
            self._ingest_url,
            data=payload,
            headers=req_headers,
            method="POST",
        )
        try:
            with self._opener.open(req, timeout=self._timeout_seconds):
                pass
        except Exception:
            # Never crash application threads if trace collector is unavailable
            pass

    def flush(self, timeout_seconds: float = 2.0) -> None:
        """Wait briefly until queued spans are drained."""
        deadline = time.monotonic() + timeout_seconds
        while not self._queue.empty() and time.monotonic() < deadline:
            time.sleep(0.01)

    def close(self) -> None:
        """Signal the background worker thread to stop."""
        if self._closed:
            return
        self._closed = True
        try:
            self._queue.put_nowait(None)
        except queue.Full:
            pass


class CompositeTraceExporter:
    """Fan-out exporter forwarding every SpanRecord to multiple child exporters."""

    def __init__(self, exporters: Sequence[TraceExporter]) -> None:
        self._exporters = list(exporters)

    def add(self, exporter: TraceExporter) -> None:
        """Append another child exporter."""
        self._exporters.append(exporter)

    def export(self, span: SpanRecord) -> None:
        """Export the span to every configured exporter, isolating individual errors."""
        for exporter in self._exporters:
            try:
                exporter.export(span)
            except Exception:
                pass


class ActiveSpan:
    """Sync and async context manager representing an active distributed tracing span."""

    def __init__(
        self,
        operation: str,
        *,
        service_name: str = "ehs-service",
        kind: SpanKind = SpanKind.INTERNAL,
        attributes: dict[str, Any] | None = None,
        exporter: TraceExporter | None = None,
        trace_id: str | None = None,
        parent_span_id: str | None = None,
        db_shard_key: str | None = None,
        http_method: str | None = None,
        http_path: str | None = None,
    ) -> None:
        self.operation = operation
        self.service_name = service_name
        self.kind = kind
        self.attributes: dict[str, Any] = dict(attributes) if attributes else {}
        self._exporter = exporter
        self._explicit_trace_id = trace_id
        self._explicit_parent_span_id = parent_span_id
        self.db_shard_key = db_shard_key
        self.http_method = http_method
        self.http_path = http_path
        self.http_status: int | None = None
        self.status: SpanStatus = SpanStatus.OK
        self.error_type: str | None = None
        self.error_message: str | None = None

        self.trace_id: str = ""
        self.span_id: str = ""
        self.parent_span_id: str | None = None
        self._start_time_ms: float = 0.0
        self._start_perf: float = 0.0
        self._trace_token: Token[str | None] | None = None
        self._span_token: Token[str | None] | None = None
        self.record: SpanRecord | None = None

    def set_attribute(self, key: str, value: Any) -> None:
        """Attach a key/value attribute to the active span."""
        self.attributes[key] = value

    def set_attributes(self, mapping: Mapping[str, Any]) -> None:
        """Attach multiple attributes to the active span."""
        self.attributes.update(mapping)

    def set_http_status(self, status_code: int) -> None:
        """Record an HTTP status code (marks span ERROR if >= 400)."""
        self.http_status = status_code
        if status_code >= 400 and self.status == SpanStatus.OK:
            self.status = SpanStatus.ERROR

    def set_db_shard_key(self, shard_key: str | None) -> None:
        """Record the database shard key targeted by this span."""
        self.db_shard_key = shard_key

    def set_status(
        self,
        status: SpanStatus | str,
        *,
        error_type: str | None = None,
        error_message: str | None = None,
    ) -> None:
        """Explicitly set span status and optional error metadata."""
        self.status = SpanStatus(status)
        if error_type is not None:
            self.error_type = error_type
        if error_message is not None:
            self.error_message = error_message

    def record_error(self, exc: BaseException | str, *, error_type: str | None = None) -> None:
        """Mark the span as ERROR and capture exception details."""
        self.status = SpanStatus.ERROR
        if isinstance(exc, BaseException):
            self.error_type = error_type or type(exc).__name__
            detail = getattr(exc, "detail", None)
            self.error_message = str(detail if detail is not None else exc)
            status_code = getattr(exc, "status_code", None)
            if isinstance(status_code, int):
                self.http_status = status_code
        else:
            self.error_type = error_type or "Error"
            self.error_message = str(exc)

    def _enter(self) -> ActiveSpan:
        self.trace_id = self._explicit_trace_id or get_current_trace_id() or generate_trace_id()
        self.parent_span_id = (
            self._explicit_parent_span_id
            if self._explicit_parent_span_id is not None
            else get_current_span_id()
        )
        self.span_id = generate_span_id()
        self._trace_token = _current_trace_id.set(self.trace_id)
        self._span_token = _current_span_id.set(self.span_id)
        self._start_time_ms = time.time() * 1000.0
        self._start_perf = time.perf_counter()
        return self

    def _exit(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        _exc_tb: TracebackType | None,
    ) -> None:
        try:
            duration_ms = round((time.perf_counter() - self._start_perf) * 1000.0, 3)
            end_time_ms = self._start_time_ms + duration_ms

            if exc_val is not None:
                self.record_error(exc_val)

            ctx = get_tenant_context()
            bag = _request_trace_meta.get() or {}
            tenant_id = ctx.effective_tenant_id if ctx is not None else bag.get("tenant_id")
            root_tenant_id = ctx.root_tenant_id if ctx is not None else bag.get("root_tenant_id")
            user_id = ctx.user_id if ctx is not None else bag.get("user_id")
            shard_key = (
                self.db_shard_key
                or (ctx.db_shard_key if ctx is not None else None)
                or bag.get("db_shard_key")
            )

            self.record = SpanRecord(
                trace_id=self.trace_id,
                span_id=self.span_id,
                parent_span_id=self.parent_span_id,
                service_name=self.service_name,
                operation=self.operation,
                kind=self.kind,
                status=self.status,
                start_time_ms=self._start_time_ms,
                end_time_ms=end_time_ms,
                duration_ms=duration_ms,
                tenant_id=tenant_id,
                root_tenant_id=root_tenant_id,
                user_id=user_id,
                db_shard_key=shard_key,
                http_method=self.http_method,
                http_path=self.http_path,
                http_status=self.http_status,
                error_type=self.error_type,
                error_message=self.error_message,
                attributes=self.attributes,
            )

            exporter = self._exporter or get_global_trace_exporter()
            if exporter is not None:
                exporter.export(self.record)
        finally:
            if self._span_token is not None:
                _current_span_id.reset(self._span_token)
            if self._trace_token is not None:
                _current_trace_id.reset(self._trace_token)

    def __enter__(self) -> ActiveSpan:
        return self._enter()

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        self._exit(exc_type, exc_val, exc_tb)

    async def __aenter__(self) -> ActiveSpan:
        return self._enter()

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        self._exit(exc_type, exc_val, exc_tb)


def start_span(
    operation: str,
    *,
    service_name: str = "ehs-service",
    kind: SpanKind = SpanKind.INTERNAL,
    attributes: dict[str, Any] | None = None,
    exporter: TraceExporter | None = None,
    trace_id: str | None = None,
    parent_span_id: str | None = None,
    db_shard_key: str | None = None,
    http_method: str | None = None,
    http_path: str | None = None,
) -> ActiveSpan:
    """Create a sync/async context manager for a child (or root) distributed tracing span."""
    return ActiveSpan(
        operation=operation,
        service_name=service_name,
        kind=kind,
        attributes=attributes,
        exporter=exporter,
        trace_id=trace_id,
        parent_span_id=parent_span_id,
        db_shard_key=db_shard_key,
        http_method=http_method,
        http_path=http_path,
    )


def _extract_error_detail(body_bytes: bytes) -> str | None:
    if not body_bytes:
        return None
    try:
        parsed = json.loads(body_bytes.decode("utf-8"))
        if isinstance(parsed, dict):
            detail = parsed.get("detail") or parsed.get("message") or parsed.get("error")
            if detail is not None:
                return str(detail)[:500]
    except Exception:
        pass
    try:
        return body_bytes.decode("utf-8", errors="replace")[:300]
    except Exception:
        return None


class TracingMiddleware:
    """Pure ASGI middleware propagating W3C traceparent/X-Trace-Id and recording SERVER spans."""

    def __init__(
        self,
        app: Callable[..., Awaitable[Any]],
        *,
        service_name: str,
        exporter: TraceExporter | None = None,
        exclude_paths: Sequence[str] = ("/internal/v1/traces/spans",),
        emit_structured_log: bool = True,
    ) -> None:
        self.app = app
        self.service_name = service_name
        self.exporter = exporter
        self.exclude_paths = tuple(exclude_paths)
        self.emit_structured_log = emit_structured_log

    async def __call__(
        self,
        scope: dict[str, Any],
        receive: Callable[..., Awaitable[Any]],
        send: Callable[..., Awaitable[Any]],
    ) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        path: str = scope.get("path", "")
        if any(path == ep or path.startswith(ep + "/") for ep in self.exclude_paths):
            await self.app(scope, receive, send)
            return

        method: str = scope.get("method", "GET")
        raw_headers = {
            k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])
        }

        tp_parsed = parse_traceparent(raw_headers.get(TRACEPARENT_HEADER.lower()))
        x_trace_id = raw_headers.get(TRACE_ID_HEADER.lower())
        x_parent_span_id = raw_headers.get(PARENT_SPAN_ID_HEADER.lower()) or raw_headers.get(
            SPAN_ID_HEADER.lower()
        )

        if tp_parsed is not None:
            trace_id, parent_span_id = tp_parsed
            if x_trace_id and x_trace_id != trace_id:
                # Honor explicit X-Trace-Id when custom trace IDs are passed
                trace_id = x_trace_id
        elif x_trace_id:
            trace_id = x_trace_id.strip()
            parent_span_id = x_parent_span_id.strip() if x_parent_span_id else None
        else:
            trace_id = generate_trace_id()
            parent_span_id = None

        meta_bag: dict[str, Any] = {}
        meta_token = _request_trace_meta.set(meta_bag)
        error_body_chunks: list[bytes] = []
        status_code_holder: list[int] = []

        span = start_span(
            f"{method} {path}",
            service_name=self.service_name,
            kind=SpanKind.SERVER,
            exporter=self.exporter,
            trace_id=trace_id,
            parent_span_id=parent_span_id,
            http_method=method,
            http_path=path,
        )

        try:
            with span:
                response_traceparent = format_traceparent(span.trace_id, span.span_id)

                async def send_wrapper(message: dict[str, Any]) -> None:
                    msg_type = message.get("type")
                    if msg_type == "http.response.start":
                        status_code = int(message.get("status", 200))
                        status_code_holder.append(status_code)
                        span.set_http_status(status_code)

                        headers = list(message.get("headers", []))
                        existing_lower = {k.lower() for k, _ in headers}
                        extra: list[tuple[bytes, bytes]] = [
                            (TRACE_ID_HEADER.lower().encode("ascii"), span.trace_id.encode("ascii")),
                            (SPAN_ID_HEADER.lower().encode("ascii"), span.span_id.encode("ascii")),
                            (
                                TRACEPARENT_HEADER.lower().encode("ascii"),
                                response_traceparent.encode("ascii"),
                            ),
                        ]
                        for hk, hv in extra:
                            if hk not in existing_lower:
                                headers.append((hk, hv))

                        message = {**message, "headers": headers}
                    elif msg_type == "http.response.body":
                        if status_code_holder and status_code_holder[0] >= 400:
                            chunk = message.get("body", b"")
                            if chunk and sum(len(c) for c in error_body_chunks) < 2048:
                                error_body_chunks.append(chunk)
                    await send(message)

                try:
                    await self.app(scope, receive, send_wrapper)
                finally:
                    if status_code_holder and status_code_holder[0] >= 400:
                        span.status = SpanStatus.ERROR
                        if not span.error_type:
                            span.error_type = f"HTTP_{status_code_holder[0]}"
                        if not span.error_message and error_body_chunks:
                            span.error_message = _extract_error_detail(b"".join(error_body_chunks))

            if self.emit_structured_log and span.record is not None:
                _logger.info(
                    json.dumps(
                        {
                            "event": "http_request",
                            "service": self.service_name,
                            "trace_id": span.record.trace_id,
                            "span_id": span.record.span_id,
                            "parent_span_id": span.record.parent_span_id,
                            "method": method,
                            "path": path,
                            "http_status": span.record.http_status,
                            "duration_ms": span.record.duration_ms,
                            "status": span.record.status.value,
                            "tenant_id": span.record.tenant_id,
                            "db_shard_key": span.record.db_shard_key,
                            "error": span.record.error_message,
                        },
                        ensure_ascii=False,
                    )
                )
        finally:
            _request_trace_meta.reset(meta_token)


_sql_traced_engines: WeakSet[Engine] = WeakSet()


def _sanitize_sql(statement: str, *, max_len: int = 500) -> str:
    cleaned = _WHITESPACE_RE.sub(" ", statement).strip()
    if len(cleaned) > max_len:
        return cleaned[:max_len] + "..."
    return cleaned


def _sql_operation_name(sanitized_sql: str) -> str:
    first_word = sanitized_sql.split(" ", 1)[0].upper() if sanitized_sql else "QUERY"
    return f"SQL {first_word}"


def attach_sql_tracing(
    sync_engine: Engine | Any,
    *,
    service_name: str,
    db_shard_key: str = "default",
    exporter: TraceExporter | None = None,
) -> None:
    """Attach SQLAlchemy cursor event hooks to emit DB SpanRecords with sanitized SQL & db_shard_key."""
    target: Engine = getattr(sync_engine, "sync_engine", sync_engine)
    if target in _sql_traced_engines:
        return

    @event.listens_for(target, "before_cursor_execute")
    def _before_cursor_execute(
        conn: Connection,
        _cursor: Any,
        statement: str,
        _parameters: Any,
        _context: Any,
        _executemany: bool,
    ) -> None:
        stack = conn.info.setdefault("_tian_sql_trace_stack", [])
        stack.append((time.time() * 1000.0, time.perf_counter(), statement))

    @event.listens_for(target, "after_cursor_execute")
    def _after_cursor_execute(
        conn: Connection,
        _cursor: Any,
        statement: str,
        _parameters: Any,
        _context: Any,
        _executemany: bool,
    ) -> None:
        stack = conn.info.get("_tian_sql_trace_stack")
        if not stack:
            return
        start_time_ms, start_perf, orig_stmt = stack.pop()

        trace_id = get_current_trace_id()
        if not trace_id:
            return

        active_exporter = exporter or get_global_trace_exporter()
        if active_exporter is None:
            return

        duration_ms = round((time.perf_counter() - start_perf) * 1000.0, 3)
        sanitized = _sanitize_sql(orig_stmt or statement)
        ctx = get_tenant_context()
        bag = _request_trace_meta.get() or {}

        record = SpanRecord(
            trace_id=trace_id,
            span_id=generate_span_id(),
            parent_span_id=get_current_span_id(),
            service_name=service_name,
            operation=_sql_operation_name(sanitized),
            kind=SpanKind.DB,
            status=SpanStatus.OK,
            start_time_ms=start_time_ms,
            end_time_ms=start_time_ms + duration_ms,
            duration_ms=duration_ms,
            tenant_id=ctx.effective_tenant_id if ctx is not None else bag.get("tenant_id"),
            root_tenant_id=ctx.root_tenant_id if ctx is not None else bag.get("root_tenant_id"),
            user_id=ctx.user_id if ctx is not None else bag.get("user_id"),
            db_shard_key=db_shard_key,
            attributes={
                "db.system": conn.dialect.name,
                "db.statement": sanitized,
                "db.shard_key": db_shard_key,
            },
        )
        active_exporter.export(record)

    @event.listens_for(target, "handle_error")
    def _handle_error(exception_context: ExceptionContext) -> None:
        conn = exception_context.connection
        stack = conn.info.get("_tian_sql_trace_stack") if conn is not None else None
        if stack:
            start_time_ms, start_perf, orig_stmt = stack.pop()
            duration_ms = round((time.perf_counter() - start_perf) * 1000.0, 3)
        else:
            start_time_ms = time.time() * 1000.0
            duration_ms = 0.0
            orig_stmt = exception_context.statement or ""

        trace_id = get_current_trace_id()
        if not trace_id:
            return

        active_exporter = exporter or get_global_trace_exporter()
        if active_exporter is None:
            return

        sanitized = _sanitize_sql(orig_stmt or exception_context.statement or "")
        err = exception_context.original_exception or exception_context.sqlalchemy_exception
        ctx = get_tenant_context()
        bag = _request_trace_meta.get() or {}

        record = SpanRecord(
            trace_id=trace_id,
            span_id=generate_span_id(),
            parent_span_id=get_current_span_id(),
            service_name=service_name,
            operation=_sql_operation_name(sanitized),
            kind=SpanKind.DB,
            status=SpanStatus.ERROR,
            start_time_ms=start_time_ms,
            end_time_ms=start_time_ms + duration_ms,
            duration_ms=duration_ms,
            tenant_id=ctx.effective_tenant_id if ctx is not None else bag.get("tenant_id"),
            root_tenant_id=ctx.root_tenant_id if ctx is not None else bag.get("root_tenant_id"),
            user_id=ctx.user_id if ctx is not None else bag.get("user_id"),
            db_shard_key=db_shard_key,
            error_type=type(err).__name__ if err is not None else "DBError",
            error_message=str(err)[:500] if err is not None else "Database error",
            attributes={
                "db.system": conn.dialect.name if conn is not None else "unknown",
                "db.statement": sanitized,
                "db.shard_key": db_shard_key,
            },
        )
        active_exporter.export(record)

    _sql_traced_engines.add(target)


__all__ = [
    "TRACEPARENT_HEADER",
    "TRACE_ID_HEADER",
    "SPAN_ID_HEADER",
    "PARENT_SPAN_ID_HEADER",
    "SpanKind",
    "SpanStatus",
    "SpanRecord",
    "TraceExporter",
    "InMemoryTraceStore",
    "HttpTraceExporter",
    "CompositeTraceExporter",
    "ActiveSpan",
    "generate_trace_id",
    "generate_span_id",
    "parse_traceparent",
    "format_traceparent",
    "get_current_trace_id",
    "get_current_span_id",
    "inject_trace_headers",
    "start_span",
    "set_global_trace_exporter",
    "get_global_trace_exporter",
    "TracingMiddleware",
    "attach_sql_tracing",
]
