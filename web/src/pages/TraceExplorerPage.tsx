import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Activity,
  AlertOctagon,
  CheckCircle2,
  Clock,
  Database,
  FileSearch,
  Link2,
  ShieldCheck,
  X,
} from 'lucide-react';
import { ProTable, type ProColumn } from '../components/ui/ProTable';
import { Button } from '../components/ui/Button';
import { SearchCard } from '../components/ui/SearchCard';
import { StatusTag, type TagTone } from '../components/ui/StatusTag';
import { useApp } from '../context/AppContext';
import { apiClient, isAbortError } from '../lib/apiClient';
import type {
  AuditChainVerifyResponse,
  AuditLogOut,
  SpanRecord,
  TraceDetail,
  TraceSummary,
} from '../types/api';

interface OrderedSpan {
  span: SpanRecord;
  depth: number;
}

function buildWaterfallOrder(spans: SpanRecord[]): OrderedSpan[] {
  const byId = new Map<string, SpanRecord>();
  const childrenMap = new Map<string | null, SpanRecord[]>();
  for (const s of spans) byId.set(s.span_id, s);
  for (const s of spans) {
    const parentKey = s.parent_span_id && byId.has(s.parent_span_id) ? s.parent_span_id : null;
    const list = childrenMap.get(parentKey) || [];
    list.push(s);
    childrenMap.set(parentKey, list);
  }
  for (const list of childrenMap.values()) {
    list.sort((a, b) => a.start_time_ms - b.start_time_ms);
  }
  const ordered: OrderedSpan[] = [];
  const visited = new Set<string>();
  const dfs = (parentId: string | null, depth: number) => {
    for (const child of childrenMap.get(parentId) || []) {
      if (visited.has(child.span_id)) continue;
      visited.add(child.span_id);
      ordered.push({ span: child, depth });
      dfs(child.span_id, depth + 1);
    }
  };
  dfs(null, 0);
  for (const s of spans) {
    if (!visited.has(s.span_id)) ordered.push({ span: s, depth: 0 });
  }
  return ordered;
}

function getBarColor(span: SpanRecord): string {
  if (span.status === 'ERROR') return 'bg-[#ff4d4f]';
  if (span.kind === 'DB') return 'bg-[#faad14]';
  if (span.kind === 'CACHE') return 'bg-[#722ed1]';
  if (span.service_name === 'frontend') return 'bg-[#1677ff]';
  if (span.service_name === 'hazard-service') return 'bg-[#52c41a]';
  return 'bg-[#13c2c2]';
}

function getServiceTone(service: string): TagTone {
  if (service === 'frontend') return 'blue';
  if (service === 'iam-service') return 'cyan';
  if (service === 'hazard-service') return 'green';
  return 'default';
}

function getKindTone(kind: string): TagTone {
  switch (kind) {
    case 'DB':
      return 'gold';
    case 'CACHE':
      return 'purple';
    case 'CLIENT':
      return 'blue';
    case 'SERVER':
      return 'cyan';
    case 'EVENT':
      return 'green';
    default:
      return 'default';
  }
}

function useDebouncedValue<T>(value: T, delayMs: number): T {
  const [debounced, setDebounced] = useState(value);
  useEffect(() => {
    const timer = window.setTimeout(() => setDebounced(value), delayMs);
    return () => window.clearTimeout(timer);
  }, [value, delayMs]);
  return debounced;
}

interface WaterfallRowProps {
  span: SpanRecord;
  depth: number;
  minStart: number;
  totalMs: number;
  isRootCause: boolean;
  isSelected: boolean;
  onSelect: (span: SpanRecord) => void;
}

const WaterfallRow = React.memo<WaterfallRowProps>(
  ({ span, depth, minStart, totalMs, isRootCause, isSelected, onSelect }) => {
    const leftPct = Math.max(0, Math.min(97, ((span.start_time_ms - minStart) / totalMs) * 100));
    const widthPct = Math.max(
      1.8,
      Math.min(100 - leftPct, (span.duration_ms / totalMs) * 100)
    );
    const isErr = span.status === 'ERROR';

    return (
      <button
        type="button"
        onClick={() => onSelect(span)}
        className={`cv-row grid w-full grid-cols-12 items-center px-3 py-2 text-left text-[12px] transition-colors ${
          isSelected
            ? 'bg-[#e6f4ff] ring-1 ring-inset ring-[#91caff]'
            : isErr
              ? 'bg-[#fff2f0]/75 hover:bg-[#fff2f0]'
              : 'hover:bg-[#fafafa]'
        }`}
      >
        <div
          className="col-span-5 flex min-w-0 items-center gap-1.5 pr-2"
          style={{ paddingLeft: `${Math.min(depth, 5) * 14}px` }}
        >
          <StatusTag tone={getKindTone(span.kind)} mono className="px-1 py-0 text-[10px]">
            {span.kind}
          </StatusTag>
          <StatusTag
            tone={getServiceTone(span.service_name)}
            mono
            className="px-1 py-0 text-[10px]"
          >
            {span.service_name}
          </StatusTag>
          <span
            className={`truncate font-mono text-[11.5px] ${
              isErr ? 'font-semibold text-[#cf1322]' : 'text-black/85'
            }`}
            title={span.operation}
          >
            {span.operation}
          </span>
          {isRootCause && (
            <span className="shrink-0 rounded-[4px] bg-[#ff4d4f] px-1.5 py-0.5 text-[9.5px] font-bold text-white">
              ROOT CAUSE
            </span>
          )}
        </div>

        <div className="col-span-7 flex items-center gap-2">
          <div className="relative h-4.5 flex-1 rounded-[3px] bg-black/5">
            <div
              className={`absolute top-1 bottom-1 rounded-[2px] ${getBarColor(span)} ${
                isRootCause ? 'ring-2 ring-[#ffa39e]' : ''
              }`}
              style={{ left: `${leftPct}%`, width: `${widthPct}%` }}
            />
          </div>
          <span className="w-16 shrink-0 text-right font-mono text-[11.5px] text-black/60">
            {span.duration_ms.toFixed(1)} ms
          </span>
        </div>
      </button>
    );
  }
);
WaterfallRow.displayName = 'WaterfallRow';

interface TraceExplorerPageProps {
  mode?: 'traces' | 'audit-logs';
}

export const TraceExplorerPage: React.FC<TraceExplorerPageProps> = ({ mode = 'traces' }) => {
  const { selectedTraceId, setSelectedTraceId, requestLogs, session, allTenants, inspectTrace } =
    useApp();

  // Trace Filter Bar state (250ms debounce)
  const [traceIdSearch, setTraceIdSearch] = useState('');
  const [serviceFilter, setServiceFilter] = useState('');
  const [statusFilter, setStatusFilter] = useState('');
  const [minDurationMs, setMinDurationMs] = useState('');
  const [shardFilter, setShardFilter] = useState('');

  const debouncedTraceId = useDebouncedValue(traceIdSearch, 250);
  const debouncedMinDuration = useDebouncedValue(minDurationMs, 250);
  const debouncedShard = useDebouncedValue(shardFilter, 250);

  // Trace Data state
  const [traces, setTraces] = useState<TraceSummary[]>([]);
  const [loadingList, setLoadingList] = useState(false);
  const [traceDetail, setTraceDetail] = useState<TraceDetail | null>(null);
  const [loadingDetail, setLoadingDetail] = useState(false);
  const [detailError, setDetailError] = useState<string | null>(null);
  const [selectedSpan, setSelectedSpan] = useState<SpanRecord | null>(null);

  // Audit Logs View state
  const [auditTenantId, setAuditTenantId] = useState('');
  const [auditKeyword, setAuditKeyword] = useState('');
  const [tenantAuditLogs, setTenantAuditLogs] = useState<AuditLogOut[]>([]);
  const [auditVerify, setAuditVerify] = useState<AuditChainVerifyResponse | null>(null);
  const [verifyingChain, setVerifyingChain] = useState(false);

  const listAbortRef = useRef<AbortController | null>(null);
  const detailAbortRef = useRef<AbortController | null>(null);

  useEffect(() => {
    if (!auditTenantId) {
      if (session?.effective_tenant_id) setAuditTenantId(session.effective_tenant_id);
      else if (allTenants[0]) setAuditTenantId(allTenants[0].id);
    }
  }, [auditTenantId, session?.effective_tenant_id, allTenants]);

  const loadTraces = useCallback(
    async (explicitSignal?: AbortSignal) => {
      listAbortRef.current?.abort();
      const controller = explicitSignal ? null : new AbortController();
      if (controller) listAbortRef.current = controller;
      const signal = explicitSignal || controller?.signal;

      setLoadingList(true);
      try {
        const params = new URLSearchParams();
        params.set('limit', '50');
        if (debouncedTraceId.trim()) params.set('trace_id', debouncedTraceId.trim());
        if (serviceFilter) params.set('service_name', serviceFilter);
        if (statusFilter) params.set('status', statusFilter);
        if (debouncedMinDuration.trim()) params.set('min_duration_ms', debouncedMinDuration.trim());
        if (debouncedShard.trim()) params.set('db_shard_key', debouncedShard.trim());

        const res = await apiClient.get<
          TraceSummary[] | { items?: TraceSummary[]; traces?: TraceSummary[] }
        >(`/iam-api/api/v1/traces?${params.toString()}`, {
          silentError: true,
          operationName: 'GET /api/v1/traces',
          signal,
        });
        const raw = res.data;
        setTraces(Array.isArray(raw) ? raw : raw.items || raw.traces || []);
      } catch (err) {
        if (isAbortError(err)) return;
      } finally {
        if (!signal?.aborted) setLoadingList(false);
      }
    },
    [debouncedTraceId, serviceFilter, statusFilter, debouncedMinDuration, debouncedShard]
  );

  const loadTraceDetail = useCallback(async (traceId: string, explicitSignal?: AbortSignal) => {
    if (!traceId) return;
    detailAbortRef.current?.abort();
    const controller = explicitSignal ? null : new AbortController();
    if (controller) detailAbortRef.current = controller;
    const signal = explicitSignal || controller?.signal;

    setLoadingDetail(true);
    setDetailError(null);
    setSelectedSpan(null);
    try {
      const res = await apiClient.get<TraceDetail>(
        `/iam-api/api/v1/traces/${encodeURIComponent(traceId)}`,
        { silentError: true, operationName: 'GET /api/v1/traces/{trace_id}', signal }
      );
      setTraceDetail(res.data);
      if (res.data.root_cause_span) setSelectedSpan(res.data.root_cause_span);
      else if (res.data.spans?.length) setSelectedSpan(res.data.spans[0]);
    } catch (err) {
      if (isAbortError(err)) return;
      setTraceDetail(null);
      setDetailError(err instanceof Error ? err.message : `未能检索到 Trace ${traceId}`);
    } finally {
      if (!signal?.aborted) setLoadingDetail(false);
    }
  }, []);

  const loadAuditLogsAndVerify = useCallback(async (tenantId: string, runVerify = false) => {
    if (!tenantId) return;
    setVerifyingChain(true);
    try {
      const logsPromise = apiClient.get<AuditLogOut[]>(
        `/iam-api/api/v1/audit/logs?tenant_id=${encodeURIComponent(tenantId)}&limit=100`,
        { silentError: true, operationName: 'GET /api/v1/audit/logs' }
      );
      const verifyPromise = runVerify
        ? apiClient.get<AuditChainVerifyResponse>(
            `/iam-api/api/v1/audit/verify?tenant_id=${encodeURIComponent(tenantId)}`,
            { silentError: true, operationName: 'GET /api/v1/audit/verify' }
          )
        : Promise.resolve(null);

      const [logsRes, verifyRes] = await Promise.allSettled([logsPromise, verifyPromise]);
      if (logsRes.status === 'fulfilled') setTenantAuditLogs(logsRes.value.data);
      if (verifyRes.status === 'fulfilled' && verifyRes.value) {
        setAuditVerify(verifyRes.value.data);
      }
    } finally {
      setVerifyingChain(false);
    }
  }, []);

  useEffect(() => {
    if (mode !== 'traces') return;
    const controller = new AbortController();
    void loadTraces(controller.signal);
    return () => controller.abort();
  }, [mode, loadTraces]);

  useEffect(() => {
    if (mode !== 'traces' || !selectedTraceId) return;
    setTraceIdSearch(selectedTraceId);
    const controller = new AbortController();
    void loadTraceDetail(selectedTraceId, controller.signal);
    return () => controller.abort();
  }, [mode, selectedTraceId, loadTraceDetail]);

  useEffect(() => {
    if (mode === 'audit-logs' && auditTenantId) {
      void loadAuditLogsAndVerify(auditTenantId, true);
    }
  }, [mode, auditTenantId, loadAuditLogsAndVerify]);

  const orderedSpans = useMemo(
    () => (traceDetail?.spans ? buildWaterfallOrder(traceDetail.spans) : []),
    [traceDetail]
  );

  const timelineBounds = useMemo(() => {
    if (!traceDetail?.spans?.length) return { minStart: 0, totalMs: 1 };
    const minStart = Math.min(...traceDetail.spans.map((s) => s.start_time_ms));
    const maxEnd = Math.max(...traceDetail.spans.map((s) => s.end_time_ms));
    return { minStart, totalMs: Math.max(1, maxEnd - minStart, traceDetail.total_duration_ms || 1) };
  }, [traceDetail]);

  const auditTenantForTrace = useMemo(() => {
    return (
      traceDetail?.audit_logs?.[0]?.tenant_id ||
      traceDetail?.spans?.find((s) => s.tenant_id)?.tenant_id ||
      session?.effective_tenant_id ||
      ''
    );
  }, [traceDetail, session?.effective_tenant_id]);

  const handleSelectSpan = useCallback((span: SpanRecord) => setSelectedSpan(span), []);

  const filteredAuditLogs = useMemo(() => {
    const q = auditKeyword.trim().toLowerCase();
    if (!q) return tenantAuditLogs;
    return tenantAuditLogs.filter(
      (l) =>
        l.action.toLowerCase().includes(q) ||
        l.resource_type.toLowerCase().includes(q) ||
        (l.trace_id || '').toLowerCase().includes(q)
    );
  }, [tenantAuditLogs, auditKeyword]);

  const auditColumns: ProColumn<AuditLogOut>[] = useMemo(
    () => [
      {
        key: 'seq',
        title: '序号',
        width: '72px',
        render: (l) => <StatusTag mono>#{l.seq_no}</StatusTag>,
        csvValue: (l) => String(l.seq_no),
      },
      {
        key: 'action',
        title: '审计动作 / 资源对象',
        render: (l) => (
          <div>
            <div className="flex items-center gap-1.5 text-[13px] font-medium text-black/88">
              <span>{l.action_label || l.action}</span>
              {l.action_label && (
                <span className="font-mono text-[11px] text-black/40">{l.action}</span>
              )}
            </div>
            <div className="text-[11.5px] text-black/45">
              {l.resource_type} · {l.resource_id.slice(0, 14)}
            </div>
          </div>
        ),
        csvValue: (l) => `${l.action_label || l.action} (${l.resource_type})`,
      },
      {
        key: 'actor',
        title: '操作人',
        width: '140px',
        render: (l) => (
          <StatusTag tone="default" mono>
            {l.actor_id.slice(0, 12)}
          </StatusTag>
        ),
        csvValue: (l) => l.actor_id,
      },
      {
        key: 'hash',
        title: 'SHA-256 哈希链指纹',
        render: (l) => (
          <code className="font-mono text-[11.5px] text-[#389e0d]">
            {l.entry_hash.slice(0, 22)}…
          </code>
        ),
        csvValue: (l) => l.entry_hash,
      },
      {
        key: 'time',
        title: '记录时间',
        width: '165px',
        render: (l) => (
          <span className="font-mono text-[12px] text-black/60">
            {new Date(l.created_at).toLocaleString()}
          </span>
        ),
        csvValue: (l) => l.created_at,
      },
      {
        key: 'trace',
        title: '关联链路',
        width: '120px',
        align: 'right',
        render: (l) =>
          l.trace_id ? (
            <button
              type="button"
              onClick={() => inspectTrace(l.trace_id!)}
              className="brand-text font-mono text-[12px] hover:underline"
            >
              {l.trace_id.slice(0, 10)}…
            </button>
          ) : (
            <span className="text-[12px] text-black/35">-</span>
          ),
        csvValue: (l) => l.trace_id || '',
      },
    ],
    [inspectTrace]
  );

  // MODE 2: Audit Logs Dedicated Page
  if (mode === 'audit-logs') {
    return (
      <div className="space-y-3.5">
        <SearchCard
          onSearch={() => auditTenantId && void loadAuditLogsAndVerify(auditTenantId, true)}
          onReset={() => setAuditKeyword('')}
        >
          <div className="flex items-center gap-2">
            <label className="text-[13px] text-black/75" htmlFor="aud-t">
              目标租户:
            </label>
            <select
              id="aud-t"
              value={auditTenantId}
              onChange={(e) => setAuditTenantId(e.target.value)}
              className="ant-input h-8 w-52 px-2.5 text-[13px]"
            >
              {allTenants.map((t) => (
                <option key={t.id} value={t.id}>
                  {t.name} ({t.code})
                </option>
              ))}
            </select>
          </div>
          <div className="flex items-center gap-2">
            <label className="text-[13px] text-black/75" htmlFor="aud-kw">
              动作/Trace ID:
            </label>
            <input
              id="aud-kw"
              value={auditKeyword}
              onChange={(e) => setAuditKeyword(e.target.value)}
              placeholder="搜索动作、资源或 Trace ID"
              className="ant-input h-8 w-52 px-2.5 text-[13px]"
            />
          </div>
        </SearchCard>

        {auditVerify && (
          <div
            className={`flex flex-wrap items-center justify-between gap-2 rounded-[6px] border px-4 py-2.5 text-[13px] ${
              auditVerify.valid
                ? 'border-[#b7eb8f] bg-[#f6ffed] text-[#135200]'
                : 'border-[#ffccc7] bg-[#fff2f0] text-[#820014]'
            }`}
          >
            <div className="flex items-center gap-2">
              <CheckCircle2 className="h-4 w-4 shrink-0 text-[#52c41a]" />
              <span>
                <strong>
                  {auditVerify.valid ? 'SHA-256 哈希链完整性校验通过' : '检测到审计链篡改断点'}
                </strong>{' '}
                — 已连续核验 <strong>{auditVerify.checked_entries}</strong> 条防篡改日志 ·{' '}
                {auditVerify.detail}
              </span>
            </div>
            <StatusTag tone={auditVerify.valid ? 'green' : 'red'}>
              {auditVerify.valid ? 'VALID' : 'BROKEN'}
            </StatusTag>
          </div>
        )}

        <ProTable
          title="SHA-256 防篡改审计日志台账"
          subtitle="基于 prev_hash + entry_hash 链式摘要，每一条审计记录与分布式 Trace ID 1:1 关联"
          columns={auditColumns}
          data={filteredAuditLogs}
          rowKey={(l) => l.id}
          loading={verifyingChain}
          onRefresh={() => auditTenantId && void loadAuditLogsAndVerify(auditTenantId, true)}
          exportFilename="ehs-audit-logs"
          toolbarLeft={
            <Button
              variant="primary"
              size="md"
              disabled={!auditTenantId}
              loading={verifyingChain}
              icon={<ShieldCheck className="h-3.5 w-3.5" />}
              onClick={() => void loadAuditLogsAndVerify(auditTenantId, true)}
            >
              {verifyingChain ? '校验中…' : '校验哈希链完整性'}
            </Button>
          }
          ariaLabel="防篡改审计日志表"
        />
      </div>
    );
  }

  // MODE 1: Full-Chain Distributed Trace Explorer
  return (
    <div className="space-y-3.5">
      <SearchCard
        onSearch={() => {
          void loadTraces();
          if (traceIdSearch.trim().length >= 16) setSelectedTraceId(traceIdSearch.trim());
        }}
        onReset={() => {
          setTraceIdSearch('');
          setServiceFilter('');
          setStatusFilter('');
          setMinDurationMs('');
          setShardFilter('');
          setSelectedTraceId(null);
        }}
      >
        <div className="flex items-center gap-2">
          <label className="text-[13px] text-black/75" htmlFor="tr-id">
            Trace ID:
          </label>
          <input
            id="tr-id"
            value={traceIdSearch}
            onChange={(e) => setTraceIdSearch(e.target.value)}
            placeholder="32 位 trace_id (250ms 防抖)"
            className="ant-input h-8 w-52 px-2.5 font-mono text-[12px]"
          />
        </div>
        <div className="flex items-center gap-2">
          <label className="text-[13px] text-black/75" htmlFor="tr-svc">
            服务:
          </label>
          <select
            id="tr-svc"
            value={serviceFilter}
            onChange={(e) => setServiceFilter(e.target.value)}
            className="ant-input h-8 w-36 px-2 text-[12.5px]"
          >
            <option value="">全部服务</option>
            <option value="frontend">frontend</option>
            <option value="iam-service">iam-service</option>
            <option value="hazard-service">hazard-service</option>
          </select>
        </div>
        <div className="flex items-center gap-2">
          <label className="text-[13px] text-black/75" htmlFor="tr-st">
            状态:
          </label>
          <select
            id="tr-st"
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
            className="ant-input h-8 w-28 px-2 text-[12.5px]"
          >
            <option value="">全部</option>
            <option value="ERROR">ERROR</option>
            <option value="OK">OK</option>
          </select>
        </div>
        <div className="flex items-center gap-2">
          <label className="text-[13px] text-black/75" htmlFor="tr-ms">
            耗时≥(ms):
          </label>
          <input
            id="tr-ms"
            type="number"
            min={0}
            value={minDurationMs}
            onChange={(e) => setMinDurationMs(e.target.value)}
            placeholder="0"
            className="ant-input h-8 w-20 px-2 font-mono text-[12px]"
          />
        </div>
        <div className="flex items-center gap-2">
          <label className="text-[13px] text-black/75" htmlFor="tr-sh">
            分片:
          </label>
          <input
            id="tr-sh"
            value={shardFilter}
            onChange={(e) => setShardFilter(e.target.value)}
            placeholder="shard_01"
            className="ant-input h-8 w-24 px-2 font-mono text-[12px]"
          />
        </div>
      </SearchCard>

      {/* Quick Pick from Client Rolling Error Buffer */}
      {requestLogs.some((r) => !r.ok) && (
        <div className="flex flex-wrap items-center gap-2 rounded-[6px] border border-[#ffccc7] bg-[#fff2f0] px-3.5 py-2 text-[12px]">
          <span className="font-semibold text-[#cf1322]">近期异常拦截快选：</span>
          {requestLogs
            .filter((r) => !r.ok)
            .slice(0, 4)
            .map((r) => (
              <button
                key={r.id}
                type="button"
                onClick={() => setSelectedTraceId(r.traceId)}
                className="inline-flex items-center gap-1 rounded-[4px] border border-[#ffa39e] bg-white px-2 py-0.5 font-mono text-[11px] font-medium text-[#cf1322] hover:bg-[#ff4d4f] hover:text-white"
              >
                <span>{r.status}</span>
                <span>{r.path.split('?')[0].slice(-22)}</span>
                <span className="opacity-70">({r.traceId.slice(0, 8)})</span>
              </button>
            ))}
        </div>
      )}

      {/* Master-Detail Split Cards */}
      <div className="grid grid-cols-1 gap-3.5 xl:grid-cols-12">
        {/* Left: Trace List */}
        <section className="ant-card p-4 xl:col-span-4">
          <div className="mb-3 flex items-center justify-between border-b border-[#f0f0f0] pb-2.5">
            <h2 className="text-[14px] font-semibold text-black/88">
              链路列表 ({traces.length})
            </h2>
            <span className="font-mono text-[11px] text-black/40">
              {loadingList ? '刷新中…' : 'GET /api/v1/traces'}
            </span>
          </div>

          <div className="max-h-[640px] space-y-2 overflow-y-auto pr-1">
            {traces.length === 0 ? (
              <div className="py-10 text-center text-[12.5px] text-black/45">
                暂无匹配追踪链路
              </div>
            ) : (
              traces.map((tr) => {
                const isSelected = tr.trace_id === selectedTraceId;
                const isErr = tr.status === 'ERROR';
                return (
                  <button
                    key={tr.trace_id}
                    type="button"
                    onClick={() => setSelectedTraceId(tr.trace_id)}
                    className={`cv-row w-full rounded-[6px] border p-3 text-left text-[12px] transition-all ${
                      isSelected
                        ? 'brand-soft-bg'
                        : isErr
                          ? 'border-[#ffccc7] bg-[#fff2f0]/50 hover:border-[#ffa39e]'
                          : 'border-[#f0f0f0] bg-white hover:border-[#d9d9d9] hover:bg-[#fafafa]'
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <div className="flex items-center gap-1.5">
                        <StatusTag tone={isErr ? 'red' : 'green'} mono className="px-1.5 py-0">
                          {tr.status}
                        </StatusTag>
                        <span className="font-mono text-[11.5px] font-medium text-black/80">
                          {tr.trace_id.slice(0, 14)}…
                        </span>
                      </div>
                      <span className="inline-flex items-center gap-1 font-mono text-[11px] text-black/55">
                        <Clock className="h-3 w-3" />
                        {Number(tr.total_duration_ms || 0).toFixed(1)} ms
                      </span>
                    </div>
                    <div className="mt-1.5 truncate font-mono text-[11.5px] text-black/85">
                      {tr.root_operation || tr.root_cause_span?.operation || 'HTTP Request'}
                    </div>
                    <div className="mt-2 flex flex-wrap items-center justify-between gap-1">
                      <div className="flex flex-wrap gap-1">
                        {(tr.services || []).map((svc) => (
                          <StatusTag
                            key={svc}
                            tone={getServiceTone(svc)}
                            mono
                            className="px-1 py-0 text-[10px]"
                          >
                            {svc}
                          </StatusTag>
                        ))}
                        {(tr.shards || []).map((sh) => (
                          <StatusTag key={sh} tone="gold" mono className="px-1 py-0 text-[10px]">
                            {sh}
                          </StatusTag>
                        ))}
                      </div>
                      <span className="font-mono text-[10.5px] text-black/40">
                        {tr.span_count} spans
                      </span>
                    </div>
                  </button>
                );
              })
            )}
          </div>
        </section>

        {/* Right: Waterfall Timeline + Span Drawer + Correlated Audit Logs */}
        <section className="space-y-3.5 xl:col-span-8">
          {loadingDetail ? (
            <div className="ant-card p-12 text-center text-[13.5px] text-black/50">
              正在重建分布式瀑布流时间轴…
            </div>
          ) : detailError ? (
            <div className="rounded-[6px] border border-[#ffccc7] bg-[#fff2f0] p-5 text-[13px] text-[#cf1322]">
              <strong>加载链路详情失败：</strong> {detailError}
            </div>
          ) : !traceDetail ? (
            <div className="ant-card p-14 text-center text-[13px] text-black/45">
              <Activity className="mx-auto mb-2.5 h-8 w-8 text-black/20" />
              请从左侧点击任意追踪链路，或点击异常横幅中的「查看全链路 (Inspect Trace)」展开瀑布流。
            </div>
          ) : (
            <>
              <div className="ant-card p-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-2">
                    <StatusTag tone={traceDetail.status === 'ERROR' ? 'red' : 'green'} mono dot>
                      {traceDetail.status}
                    </StatusTag>
                    <h2 className="font-mono text-[13.5px] font-semibold text-black/88">
                      Trace: {traceDetail.trace_id}
                    </h2>
                  </div>
                  <div className="flex flex-wrap items-center gap-2 text-[12px] text-black/60">
                    <span>
                      耗时:{' '}
                      <strong className="font-mono text-black/88">
                        {traceDetail.total_duration_ms.toFixed(2)} ms
                      </strong>
                    </span>
                    <span>·</span>
                    <span>
                      Span: <strong className="font-mono">{traceDetail.span_count}</strong>
                    </span>
                    {(traceDetail.shards || []).map((sh) => (
                      <StatusTag key={sh} tone="gold" mono>
                        <Database className="h-3 w-3" /> {sh}
                      </StatusTag>
                    ))}
                  </div>
                </div>

                {traceDetail.root_cause_span && (
                  <div className="mt-3 flex flex-wrap items-center justify-between gap-2 rounded-[6px] border border-[#ffccc7] bg-[#fff2f0] px-3.5 py-2.5 text-[12.5px] text-[#820014]">
                    <div className="flex items-start gap-2">
                      <AlertOctagon className="mt-0.5 h-4 w-4 shrink-0 text-[#ff4d4f]" />
                      <div>
                        <div className="font-semibold">
                          根因 Span：[{traceDetail.root_cause_span.service_name}]{' '}
                          <code className="font-mono">{traceDetail.root_cause_span.operation}</code>
                        </div>
                        <div className="mt-0.5 text-[#cf1322]">
                          {traceDetail.root_cause_span.error_message || 'Span 标记为 ERROR'}
                        </div>
                      </div>
                    </div>
                    <button
                      type="button"
                      onClick={() => setSelectedSpan(traceDetail.root_cause_span)}
                      className="rounded-[4px] bg-[#ff4d4f] px-2.5 py-1 text-[12px] font-medium text-white hover:bg-[#cf1322]"
                    >
                      定位根因属性
                    </button>
                  </div>
                )}

                {/* Proportional Waterfall Timeline */}
                <div className="mt-3.5 overflow-hidden rounded-[6px] border border-[#f0f0f0]">
                  <div className="sticky top-0 grid grid-cols-12 border-b border-[#f0f0f0] bg-[#fafafa] px-3 py-2 text-[11.5px] font-semibold text-black/65">
                    <div className="col-span-5">服务 / 操作层级 (Span Hierarchy)</div>
                    <div className="col-span-7 flex justify-between font-mono text-[10.5px] text-black/45">
                      <span>0 ms</span>
                      <span>{(timelineBounds.totalMs * 0.25).toFixed(1)} ms</span>
                      <span>{(timelineBounds.totalMs * 0.5).toFixed(1)} ms</span>
                      <span>{(timelineBounds.totalMs * 0.75).toFixed(1)} ms</span>
                      <span>{timelineBounds.totalMs.toFixed(1)} ms</span>
                    </div>
                  </div>
                  <div className="max-h-[380px] divide-y divide-[#f5f5f5] overflow-y-auto">
                    {orderedSpans.map(({ span, depth }) => (
                      <WaterfallRow
                        key={span.span_id}
                        span={span}
                        depth={depth}
                        minStart={timelineBounds.minStart}
                        totalMs={timelineBounds.totalMs}
                        isRootCause={traceDetail.root_cause_span?.span_id === span.span_id}
                        isSelected={selectedSpan?.span_id === span.span_id}
                        onSelect={handleSelectSpan}
                      />
                    ))}
                  </div>
                </div>
              </div>

              {/* Span Detail Inspector */}
              {selectedSpan && (
                <div className="ant-card p-4">
                  <div className="flex items-start justify-between gap-2 border-b border-[#f0f0f0] pb-2.5">
                    <div>
                      <div className="flex flex-wrap items-center gap-1.5">
                        <FileSearch className="h-4 w-4 text-[#1677ff]" />
                        <h3 className="font-mono text-[13.5px] font-semibold text-black/88">
                          {selectedSpan.operation}
                        </h3>
                        <StatusTag tone={getServiceTone(selectedSpan.service_name)} mono>
                          {selectedSpan.service_name}
                        </StatusTag>
                        <StatusTag tone={getKindTone(selectedSpan.kind)} mono>
                          {selectedSpan.kind}
                        </StatusTag>
                        {selectedSpan.http_status && (
                          <StatusTag
                            tone={selectedSpan.http_status >= 400 ? 'red' : 'green'}
                            mono
                          >
                            HTTP {selectedSpan.http_status}
                          </StatusTag>
                        )}
                      </div>
                      <div className="mt-1 font-mono text-[11px] text-black/45">
                        span_id={selectedSpan.span_id} · parent={selectedSpan.parent_span_id || 'ROOT'} ·{' '}
                        {selectedSpan.duration_ms.toFixed(2)} ms
                      </div>
                    </div>
                    <button
                      type="button"
                      onClick={() => setSelectedSpan(null)}
                      aria-label="收起 Span 详情"
                      className="rounded p-1 text-black/40 hover:bg-[#f5f5f5] hover:text-black"
                    >
                      <X className="h-4 w-4" />
                    </button>
                  </div>

                  <div className="mt-3 grid grid-cols-2 gap-2 text-[12px] sm:grid-cols-4">
                    <div className="rounded-[4px] bg-[#fafafa] p-2">
                      <div className="text-[10.5px] text-black/45">db_shard_key</div>
                      <div className="font-mono font-semibold text-[#d46b08]">
                        {selectedSpan.db_shard_key || '-'}
                      </div>
                    </div>
                    <div className="rounded-[4px] bg-[#fafafa] p-2">
                      <div className="text-[10.5px] text-black/45">tenant_id</div>
                      <div className="truncate font-mono text-black/80">
                        {selectedSpan.tenant_id || '-'}
                      </div>
                    </div>
                    <div className="rounded-[4px] bg-[#fafafa] p-2">
                      <div className="text-[10.5px] text-black/45">user_id</div>
                      <div className="truncate font-mono text-black/80">
                        {selectedSpan.user_id || '-'}
                      </div>
                    </div>
                    <div className="rounded-[4px] bg-[#fafafa] p-2">
                      <div className="text-[10.5px] text-black/45">HTTP Path</div>
                      <div className="truncate font-mono text-black/80">
                        {selectedSpan.http_method
                          ? `${selectedSpan.http_method} ${selectedSpan.http_path || ''}`
                          : '-'}
                      </div>
                    </div>
                  </div>

                  {(selectedSpan.error_type || selectedSpan.error_message) && (
                    <div className="mt-3 rounded-[6px] border border-[#ffccc7] bg-[#fff2f0] p-3 text-[12.5px] text-[#cf1322]">
                      <div className="font-mono font-semibold">
                        {selectedSpan.error_type || 'ERROR'}
                      </div>
                      <div className="mt-0.5">{selectedSpan.error_message}</div>
                    </div>
                  )}

                  {typeof selectedSpan.attributes?.['db.statement'] === 'string' && (
                    <div className="mt-3">
                      <div className="mb-1 text-[12px] font-medium text-black/70">
                        脱敏 SQL 语句 (`db.statement`)
                      </div>
                      <pre className="overflow-x-auto rounded-[6px] bg-[#001529] p-3 font-mono text-[11.5px] text-[#ffd591]">
                        {selectedSpan.attributes['db.statement']}
                      </pre>
                    </div>
                  )}

                  <div className="mt-3">
                    <div className="mb-1 text-[12px] font-medium text-black/70">
                      Span 扩展属性 (PEP / MCP / Cache)
                    </div>
                    <pre className="max-h-44 overflow-auto rounded-[6px] bg-[#001529] p-3 font-mono text-[11.5px] text-[#91caff]">
                      {JSON.stringify(selectedSpan.attributes || {}, null, 2)}
                    </pre>
                  </div>
                </div>
              )}

              {/* Correlated SHA-256 Audit Logs */}
              <div className="ant-card p-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h3 className="flex items-center gap-2 text-[13.5px] font-semibold text-black/88">
                    <Link2 className="h-4 w-4 text-[#52c41a]" />
                    关联防篡改审计日志 (SHA-256 Hash Chain)
                  </h3>
                  <Button
                    variant="default"
                    size="sm"
                    disabled={!auditTenantForTrace}
                    loading={verifyingChain}
                    icon={<ShieldCheck className="h-3.5 w-3.5 text-[#52c41a]" />}
                    onClick={() => void loadAuditLogsAndVerify(auditTenantForTrace, true)}
                  >
                    {verifyingChain ? '校验中…' : '校验哈希链'}
                  </Button>
                </div>

                {auditVerify && (
                  <div
                    className={`mt-2.5 flex items-center gap-2 rounded-[6px] border px-3 py-2 text-[12px] ${
                      auditVerify.valid
                        ? 'border-[#b7eb8f] bg-[#f6ffed] text-[#135200]'
                        : 'border-[#ffccc7] bg-[#fff2f0] text-[#820014]'
                    }`}
                  >
                    <CheckCircle2 className="h-4 w-4 shrink-0 text-[#52c41a]" />
                    <span>
                      <strong>{auditVerify.valid ? '哈希链完整性校验通过' : '检测到篡改断点'}</strong> — 已校验{' '}
                      <strong>{auditVerify.checked_entries}</strong> 条 · {auditVerify.detail}
                    </span>
                  </div>
                )}

                <div className="mt-3 space-y-2">
                  {(traceDetail.audit_logs?.length
                    ? traceDetail.audit_logs
                    : tenantAuditLogs.slice(0, 5)
                  ).length === 0 ? (
                    <div className="rounded-[6px] border border-dashed border-[#d9d9d9] p-4 text-center text-[12px] text-black/45">
                      本次 Trace 未产生写入型 IAM 审计日志；点击右上角「校验哈希链」可核验当前租户审计链。
                    </div>
                  ) : (
                    (traceDetail.audit_logs?.length
                      ? traceDetail.audit_logs
                      : tenantAuditLogs.slice(0, 5)
                    ).map((log) => (
                      <div
                        key={log.id}
                        className="cv-row flex flex-wrap items-center justify-between gap-2 rounded-[6px] border border-[#f0f0f0] bg-[#fafafa] px-3 py-2 text-[12px]"
                      >
                        <div className="flex flex-wrap items-center gap-2">
                          <StatusTag mono>#{log.seq_no}</StatusTag>
                          <span className="font-mono font-semibold text-black/88">
                            {log.action}
                          </span>
                          <span className="text-black/50">
                            {log.resource_type}/{log.resource_id.slice(0, 10)}
                          </span>
                        </div>
                        <code className="font-mono text-[11px] text-[#389e0d]">
                          sha256: {log.entry_hash.slice(0, 18)}…
                        </code>
                      </div>
                    ))
                  )}
                </div>
              </div>
            </>
          )}
        </section>
      </div>
    </div>
  );
};
