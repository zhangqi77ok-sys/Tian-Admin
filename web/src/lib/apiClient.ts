import type { ApiErrorEvent, RequestLogEntry, SpanRecord } from '../types/api';

const MAX_LOG_ENTRIES = 100;

export interface ApiClientContext {
  accessToken: string | null;
  refreshToken: string | null;
  signedInternalContext: string | null;
  userId: string | null;
  tenantId: string | null;
  rootTenantId: string | null;
  dbShardKey: string | null;
}

export interface ApiRequestOptions {
  method?: string;
  body?: unknown;
  headers?: Record<string, string>;
  /** Override auth mode: 'iam' uses Bearer token, 'hazard' uses X-Internal-Context */
  service?: 'iam' | 'hazard';
  /** Suppress global error toast/banner for expected probes */
  silentError?: boolean;
  /** Optional custom span operation name */
  operationName?: string;
  /** Optional explicit signed internal context override */
  internalContextOverride?: string;
  /** Optional AbortSignal to cancel stale in-flight requests */
  signal?: AbortSignal;
  /** Skip automatic X-Tenant-Id injection (platform-wide IoT views). */
  omitTenantHeader?: boolean;
  /** Deduplicate identical concurrent GET requests (default: true for GET) */
  dedupe?: boolean;
  /** Optional explicit Idempotency-Key for mutating requests (auto-generated UUIDv4 if omitted) */
  idempotencyKey?: string;
  /** Internal flag preventing infinite 401 refresh loops */
  _isRetry?: boolean;
}

export interface ApiResponse<T> {
  data: T;
  status: number;
  traceId: string;
  spanId: string;
  durationMs: number;
  headers: Headers;
}

export class ApiClientError extends Error {
  status: number;
  traceId: string;
  reason: string;
  path: string;
  payload?: unknown;

  constructor(
    message: string,
    opts: { status: number; traceId: string; reason: string; path: string; payload?: unknown }
  ) {
    super(message);
    this.name = 'ApiClientError';
    this.status = opts.status;
    this.traceId = opts.traceId;
    this.reason = opts.reason;
    this.path = opts.path;
    this.payload = opts.payload;
  }
}

export function isAbortError(err: unknown): boolean {
  return (
    (err instanceof DOMException && err.name === 'AbortError') ||
    (err instanceof Error && err.name === 'AbortError')
  );
}

type LogListener = (logs: RequestLogEntry[]) => void;
type ErrorListener = (err: ApiErrorEvent) => void;

function randomHex(byteLength: number): string {
  const bytes = new Uint8Array(byteLength);
  crypto.getRandomValues(bytes);
  return Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('');
}

export function generateTraceId(): string {
  return randomHex(16); // 32 hex chars
}

export function generateSpanId(): string {
  return randomHex(8); // 16 hex chars
}

export function formatTraceparent(traceId: string, spanId: string): string {
  return `00-${traceId}-${spanId}-01`;
}

function parseErrorReason(status: number, body: unknown, fallbackText: string): string {
  if (status === 409 && body && typeof body === 'object' && (body as Record<string, unknown>).code === 'IDEMPOTENCY_IN_PROGRESS') {
    return '请求正在处理中，请勿重复提交';
  }
  if (status === 429) {
    return '请求过于频繁，请稍后再试';
  }
  if (body && typeof body === 'object') {
    const obj = body as Record<string, unknown>;
    if (typeof obj.detail === 'string' && obj.detail.trim()) {
      return obj.detail;
    }
    if (Array.isArray(obj.detail)) {
      return obj.detail
        .map((item) => {
          if (item && typeof item === 'object' && 'msg' in item) {
            const loc = Array.isArray((item as { loc?: unknown }).loc)
              ? `${(item as { loc: unknown[] }).loc.join('.')}: `
              : '';
            return `${loc}${String((item as { msg: unknown }).msg)}`;
          }
          return JSON.stringify(item);
        })
        .join('; ');
    }
    if (typeof obj.message === 'string' && obj.message.trim()) {
      return obj.message;
    }
    if (typeof obj.error === 'string' && obj.error.trim()) {
      return obj.error;
    }
  }
  if (fallbackText && fallbackText.trim()) {
    return fallbackText.slice(0, 240);
  }
  return `HTTP ${status} 请求失败`;
}

function createAbortException(): DOMException {
  return new DOMException('The operation was aborted.', 'AbortError');
}

function raceWithSignal<T>(promise: Promise<T>, signal?: AbortSignal): Promise<T> {
  if (!signal) return promise;
  if (signal.aborted) {
    return Promise.reject(createAbortException());
  }
  return new Promise<T>((resolve, reject) => {
    const onAbort = () => reject(createAbortException());
    signal.addEventListener('abort', onAbort, { once: true });
    promise.then(
      (val) => {
        signal.removeEventListener('abort', onAbort);
        resolve(val);
      },
      (err) => {
        signal.removeEventListener('abort', onAbort);
        reject(err);
      }
    );
  });
}

class CentralizedApiClient {
  private ctx: ApiClientContext = {
    accessToken: null,
    refreshToken: null,
    signedInternalContext: null,
    userId: null,
    tenantId: null,
    rootTenantId: null,
    dbShardKey: null,
  };

  private requestLogs: RequestLogEntry[] = [];
  private logListeners = new Set<LogListener>();
  private errorListeners = new Set<ErrorListener>();
  private inFlightGets = new Map<string, Promise<ApiResponse<unknown>>>();
  private inFlightRefresh: Promise<boolean> | null = null;
  private onRefreshHandler: (() => Promise<boolean>) | null = null;
  private onAuthExpiredHandler: (() => void) | null = null;
  private reportFrontendSpans = true;

  setSessionHandlers(handlers: {
    onRefresh?: () => Promise<boolean>;
    onAuthExpired?: () => void;
  }): void {
    this.onRefreshHandler = handlers.onRefresh ?? null;
    this.onAuthExpiredHandler = handlers.onAuthExpired ?? null;
  }

  setContext(next: Partial<ApiClientContext>): void {
    this.ctx = { ...this.ctx, ...next };
  }

  getContext(): ApiClientContext {
    return this.ctx;
  }

  getLogs(): RequestLogEntry[] {
    return this.requestLogs;
  }

  clearLogs(): void {
    this.requestLogs = [];
    this.notifyLogs();
  }

  subscribeLogs(listener: LogListener): () => void {
    this.logListeners.add(listener);
    listener(this.requestLogs);
    return () => {
      this.logListeners.delete(listener);
    };
  }

  subscribeErrors(listener: ErrorListener): () => void {
    this.errorListeners.add(listener);
    return () => {
      this.errorListeners.delete(listener);
    };
  }

  private notifyLogs(): void {
    const snapshot = [...this.requestLogs];
    for (const listener of this.logListeners) {
      listener(snapshot);
    }
  }

  private emitError(event: ApiErrorEvent): void {
    for (const listener of this.errorListeners) {
      listener(event);
    }
  }

  private pushLog(entry: RequestLogEntry): void {
    this.requestLogs = [entry, ...this.requestLogs].slice(0, MAX_LOG_ENTRIES);
    this.notifyLogs();
  }

  private reportSpanToCollector(span: SpanRecord): void {
    if (!this.reportFrontendSpans || !this.ctx.accessToken) return;
    // Fire-and-forget; never recurse or surface errors to UI
    void window
      .fetch('/iam-api/internal/v1/traces/spans', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Authorization: `Bearer ${this.ctx.accessToken}`,
        },
        body: JSON.stringify(span),
      })
      .catch(() => {
        // Silently ignore telemetry collector unavailability
      });
  }

  async request<T>(url: string, options: ApiRequestOptions = {}): Promise<ApiResponse<T>> {
    const method = (options.method || 'GET').toUpperCase();
    const shouldDedupe = method === 'GET' && options.dedupe !== false;

    if (options.signal?.aborted) {
      throw createAbortException();
    }

    if (shouldDedupe) {
      const dedupeKey = [
        method,
        url,
        this.ctx.tenantId || '',
        this.ctx.userId || '',
        options.internalContextOverride || '',
      ].join('|');
      const existing = this.inFlightGets.get(dedupeKey);
      if (existing) {
        return raceWithSignal(existing as Promise<ApiResponse<T>>, options.signal);
      }

      // If caller passed a signal and is the sole initiator, forward the signal directly
      const promise = this.executeRequest<T>(url, method, options).finally(() => {
        if (this.inFlightGets.get(dedupeKey) === promise) {
          this.inFlightGets.delete(dedupeKey);
        }
      });
      this.inFlightGets.set(dedupeKey, promise as Promise<ApiResponse<unknown>>);
      return raceWithSignal(promise, options.signal);
    }

    // In-flight deduplication for mutating requests carrying an explicit Idempotency-Key
    if (options.idempotencyKey && ['POST', 'PUT', 'PATCH', 'DELETE'].includes(method)) {
      const mutKey = `mut|${method}|${url}|${options.idempotencyKey}`;
      const existing = this.inFlightGets.get(mutKey);
      if (existing) {
        return raceWithSignal(existing as Promise<ApiResponse<T>>, options.signal);
      }
      const promise = this.executeRequest<T>(url, method, options).finally(() => {
        if (this.inFlightGets.get(mutKey) === promise) {
          this.inFlightGets.delete(mutKey);
        }
      });
      this.inFlightGets.set(mutKey, promise as Promise<ApiResponse<unknown>>);
      return raceWithSignal(promise, options.signal);
    }

    return this.executeRequest<T>(url, method, options);
  }

  private async executeRequest<T>(
    url: string,
    method: string,
    options: ApiRequestOptions
  ): Promise<ApiResponse<T>> {
    const service: 'iam-service' | 'hazard-service' | 'unknown' =
      options.service === 'hazard' || url.startsWith('/hazard-api')
        ? 'hazard-service'
        : options.service === 'iam' || url.startsWith('/iam-api')
          ? 'iam-service'
          : 'unknown';

    const generatedTraceId = generateTraceId();
    const spanId = generateSpanId();
    const traceparent = formatTraceparent(generatedTraceId, spanId);

    const headers = new Headers(options.headers || {});
    headers.set('traceparent', traceparent);
    headers.set('X-Trace-Id', generatedTraceId);
    headers.set('X-Span-Id', spanId);
    if (!options.omitTenantHeader && this.ctx.tenantId && !headers.has('X-Tenant-Id')) {
      headers.set('X-Tenant-Id', this.ctx.tenantId);
    }
    if (['POST', 'PUT', 'PATCH', 'DELETE'].includes(method) && !headers.has('Idempotency-Key')) {
      const autoKey =
        options.idempotencyKey ||
        (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function'
          ? crypto.randomUUID()
          : `${Date.now()}-${randomHex(8)}`);
      headers.set('Idempotency-Key', autoKey);
    }

    const isFormData = typeof FormData !== 'undefined' && options.body instanceof FormData;
    if (options.body !== undefined && !isFormData && !headers.has('Content-Type')) {
      headers.set('Content-Type', 'application/json');
    }

    if (service === 'hazard-service') {
      const ctxToken = options.internalContextOverride || this.ctx.signedInternalContext;
      if (ctxToken && !headers.has('X-Internal-Context')) {
        headers.set('X-Internal-Context', ctxToken);
      }
    } else {
      if (this.ctx.accessToken && !headers.has('Authorization')) {
        headers.set('Authorization', `Bearer ${this.ctx.accessToken}`);
      }
      if (this.ctx.userId && !headers.has('X-Actor-Id')) {
        headers.set('X-Actor-Id', this.ctx.userId);
      }
    }

    const startTimeMs = Date.now();
    const perfStart = performance.now();

    let response: Response;
    try {
      response = await window.fetch(url, {
        method,
        headers,
        body:
          options.body === undefined
            ? undefined
            : isFormData
              ? (options.body as FormData)
              : JSON.stringify(options.body),
        signal: options.signal,
      });
    } catch (networkErr) {
      // Intentional AbortController cancellations should never emit UI error banners
      if (isAbortError(networkErr)) {
        throw networkErr;
      }

      const endTimeMs = Date.now();
      const durationMs = Math.round((performance.now() - perfStart) * 100) / 100;
      const reason =
        networkErr instanceof Error
          ? `网络或代理连接失败: ${networkErr.message}`
          : '网络请求失败，请检查后端服务 (8001/8002) 是否已启动';

      this.pushLog({
        id: `${generatedTraceId}-${spanId}`,
        timestamp: startTimeMs,
        service,
        method,
        path: url,
        status: 0,
        durationMs,
        traceId: generatedTraceId,
        spanId,
        ok: false,
        errorMessage: reason,
        tenantId: this.ctx.tenantId,
        dbShardKey: this.ctx.dbShardKey,
      });

      if (!options.silentError) {
        this.emitError({
          id: `${generatedTraceId}-${spanId}`,
          timestamp: endTimeMs,
          status: 503,
          method,
          path: url,
          reason,
          traceId: generatedTraceId,
          service,
        });
      }

      throw new ApiClientError(reason, {
        status: 503,
        traceId: generatedTraceId,
        reason,
        path: url,
      });
    }

    const endTimeMs = Date.now();
    const durationMs = Math.round((performance.now() - perfStart) * 100) / 100;
    const responseTraceId = response.headers.get('X-Trace-Id') || generatedTraceId;

    const rawText = await response.text();
    let parsedBody: unknown = null;
    if (rawText) {
      try {
        parsedBody = JSON.parse(rawText);
      } catch {
        parsedBody = rawText;
      }
    }

    const ok = response.ok;
    const errorReason = ok ? undefined : parseErrorReason(response.status, parsedBody, rawText);

    this.pushLog({
      id: `${responseTraceId}-${spanId}`,
      timestamp: startTimeMs,
      service,
      method,
      path: url,
      status: response.status,
      durationMs,
      traceId: responseTraceId,
      spanId,
      ok,
      errorMessage: errorReason,
      tenantId: this.ctx.tenantId,
      dbShardKey: this.ctx.dbShardKey,
    });

    // Report frontend CLIENT span unless this call itself is to the trace collector
    const isTraceEndpoint =
      url.includes('/internal/v1/traces/spans') || url.includes('/api/v1/traces');
    if (!isTraceEndpoint) {
      this.reportSpanToCollector({
        trace_id: responseTraceId,
        span_id: spanId,
        parent_span_id: null,
        service_name: 'frontend',
        operation: options.operationName || `${method} ${url.split('?')[0]}`,
        kind: 'CLIENT',
        status: ok ? 'OK' : 'ERROR',
        start_time_ms: startTimeMs,
        end_time_ms: endTimeMs,
        duration_ms: durationMs,
        tenant_id: this.ctx.tenantId,
        root_tenant_id: this.ctx.rootTenantId,
        user_id: this.ctx.userId,
        db_shard_key: this.ctx.dbShardKey,
        http_method: method,
        http_path: url,
        http_status: response.status,
        error_type: ok ? null : `HTTP_${response.status}`,
        error_message: errorReason || null,
        attributes: {
          'http.target': url,
          'peer.service': service,
          'browser.origin': window.location.origin,
        },
      });
    }

    if (!ok) {
      // Transparent silent refresh on 401 (once per request, deduplicated across parallel calls)
      const isAuthEndpoint =
        url.includes('/auth/login') || url.includes('/auth/refresh');
      if (
        response.status === 401 &&
        service === 'iam-service' &&
        !isAuthEndpoint &&
        !options._isRetry &&
        this.ctx.accessToken
      ) {
        if (!this.inFlightRefresh) {
          this.inFlightRefresh = (
            this.onRefreshHandler ? this.onRefreshHandler() : Promise.resolve(false)
          ).finally(() => {
            this.inFlightRefresh = null;
          });
        }
        const refreshed = await this.inFlightRefresh;
        if (refreshed) {
          return this.executeRequest<T>(url, method, { ...options, _isRetry: true });
        }
        this.onAuthExpiredHandler?.();
        throw new ApiClientError('登录状态已过期，请重新登录', {
          status: 401,
          traceId: responseTraceId,
          reason: '登录状态已过期，请重新登录',
          path: url,
          payload: parsedBody,
        });
      }

      const reason = errorReason || `HTTP ${response.status}`;
      if (!options.silentError) {
        this.emitError({
          id: `${responseTraceId}-${spanId}`,
          timestamp: endTimeMs,
          status: response.status,
          method,
          path: url,
          reason,
          traceId: responseTraceId,
          service,
        });
      }
      throw new ApiClientError(reason, {
        status: response.status,
        traceId: responseTraceId,
        reason,
        path: url,
        payload: parsedBody,
      });
    }

    return {
      data: parsedBody as T,
      status: response.status,
      traceId: responseTraceId,
      spanId,
      durationMs,
      headers: response.headers,
    };
  }

  get<T>(url: string, options?: Omit<ApiRequestOptions, 'method' | 'body'>) {
    return this.request<T>(url, { ...options, method: 'GET' });
  }

  post<T>(url: string, body?: unknown, options?: Omit<ApiRequestOptions, 'method' | 'body'>) {
    return this.request<T>(url, { ...options, method: 'POST', body });
  }

  put<T>(url: string, body?: unknown, options?: Omit<ApiRequestOptions, 'method' | 'body'>) {
    return this.request<T>(url, { ...options, method: 'PUT', body });
  }

  patch<T>(url: string, body?: unknown, options?: Omit<ApiRequestOptions, 'method' | 'body'>) {
    return this.request<T>(url, { ...options, method: 'PATCH', body });
  }

  delete<T>(url: string, options?: Omit<ApiRequestOptions, 'method' | 'body'>) {
    return this.request<T>(url, { ...options, method: 'DELETE' });
  }
}

export const apiClient = new CentralizedApiClient();
