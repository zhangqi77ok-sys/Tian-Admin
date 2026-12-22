import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  Activity,
  BookOpen,
  Building2,
  Clock,
  Database,
  FileCheck2,
  FlaskConical,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  Trees,
  Users,
} from 'lucide-react';
import { ProTable, type ProColumn } from '../components/ui/ProTable';
import { StatusTag } from '../components/ui/StatusTag';
import { Button } from '../components/ui/Button';
import { useApp } from '../context/AppContext';
import { useDict } from '../context/DictContext';
import { apiClient } from '../lib/apiClient';
import type { RequestLogEntry, RouteId, TraceSummary, UserOut } from '../types/api';

const QUICK_SHORTCUTS: {
  route: RouteId;
  label: string;
  desc: string;
  icon: React.ComponentType<{ className?: string }>;
  bg: string;
  fg: string;
}[] = [
  {
    route: 'tenants',
    label: '租户管理',
    desc: '集团与下级单位',
    icon: Building2,
    bg: 'bg-[#e6f4ff]',
    fg: 'text-[#1677ff]',
  },
  {
    route: 'org-grids',
    label: '部门管理',
    desc: '多级组织架构',
    icon: Trees,
    bg: 'bg-[#f6ffed]',
    fg: 'text-[#52c41a]',
  },
  {
    route: 'users',
    label: '用户管理',
    desc: '账号角色与离职',
    icon: Users,
    bg: 'bg-[#e6fffb]',
    fg: 'text-[#13c2c2]',
  },
  {
    route: 'roles',
    label: '角色管理',
    desc: '菜单与数据范围',
    icon: ShieldCheck,
    bg: 'bg-[#fff7e6]',
    fg: 'text-[#fa8c16]',
  },
  {
    route: 'simulator',
    label: '权限检测工具',
    desc: '一键排查访问权限',
    icon: FlaskConical,
    bg: 'bg-[#f9f0ff]',
    fg: 'text-[#722ed1]',
  },
  {
    route: 'traces',
    label: '全链路追踪',
    desc: '故障根因定位',
    icon: Activity,
    bg: 'bg-[#fff2f0]',
    fg: 'text-[#ff4d4f]',
  },
];

export const DashboardPage: React.FC = () => {
  const {
    allTenants,
    session,
    snapshot,
    currentUser,
    requestLogs,
    navigate,
    inspectTrace,
    refreshTenants,
  } = useApp();
  const { tDict } = useDict();

  const [usersCount, setUsersCount] = useState(0);
  const [recentTraces, setRecentTraces] = useState<TraceSummary[]>([]);
  const [loading, setLoading] = useState(false);

  const loadMetrics = useCallback(async () => {
    setLoading(true);
    try {
      await refreshTenants();
      const [tracesRes, usersRes] = await Promise.allSettled([
        apiClient.get<TraceSummary[] | { items?: TraceSummary[]; traces?: TraceSummary[] }>(
          '/iam-api/api/v1/traces?limit=30',
          { silentError: true, operationName: 'GET /api/v1/traces (dashboard)' }
        ),
        apiClient.get<UserOut[]>('/iam-api/api/v1/users', {
          silentError: true,
          operationName: 'GET /api/v1/users (dashboard)',
        }),
      ]);

      if (tracesRes.status === 'fulfilled') {
        const raw = tracesRes.value.data;
        setRecentTraces(Array.isArray(raw) ? raw : raw.items || raw.traces || []);
      }
      if (usersRes.status === 'fulfilled' && Array.isArray(usersRes.value.data)) {
        setUsersCount(usersRes.value.data.filter((u) => u.status === 'ACTIVE').length);
      }
    } finally {
      setLoading(false);
    }
  }, [refreshTenants]);

  useEffect(() => {
    void loadMetrics();
  }, [loadMetrics]);

  const currentTenant = allTenants.find((t) => t.id === session?.effective_tenant_id);
  const rootTenant = allTenants.find((t) => t.id === session?.root_tenant_id);

  const scopeCode =
    snapshot?.data_scopes?.hazard?.scope_type ||
    snapshot?.data_scopes?.['*']?.scope_type ||
    'TENANT';
  const scopeDisplay = tDict('data_scope', scopeCode);

  const shardCount = useMemo(() => {
    return new Set(allTenants.map((t) => t.db_shard_key || 'default')).size;
  }, [allTenants]);

  const groupDistribution = useMemo(() => {
    const map = new Map<string, { label: string; count: number; tenants: string[] }>();
    for (const t of allTenants) {
      const root = allTenants.find((r) => r.id === t.root_tenant_id);
      const groupName = root?.name || '平台管理中心';
      const entry = map.get(groupName) || { label: groupName, count: 0, tenants: [] };
      entry.count += 1;
      entry.tenants.push(t.name);
      map.set(groupName, entry);
    }
    return Array.from(map.values());
  }, [allTenants]);

  const latencyStats = useMemo(() => {
    const durations = recentTraces
      .map((t) => Number(t.total_duration_ms || 0))
      .filter((d) => d > 0)
      .sort((a, b) => a - b);
    if (durations.length === 0) return { avg: 0, p95: 0 };
    const sum = durations.reduce((a, b) => a + b, 0);
    const p95Idx = Math.min(durations.length - 1, Math.floor(durations.length * 0.95));
    return { avg: sum / durations.length, p95: durations[p95Idx] };
  }, [recentTraces]);

  const errorTraces = useMemo(
    () => recentTraces.filter((t) => t.status === 'ERROR'),
    [recentTraces]
  );
  const local403Count = requestLogs.filter((r) => r.status === 403 || r.status === 401).length;
  const groupCount = allTenants.filter((t) => t.tenant_type === 'GROUP' && !t.is_platform).length;
  const subCount = allTenants.filter((t) => t.tenant_type === 'SUBSIDIARY').length;
  const plantCount = allTenants.filter((t) => t.tenant_type === 'PLANT').length;

  const recentLogColumns: ProColumn<RequestLogEntry>[] = useMemo(
    () => [
      {
        key: 'status',
        title: '结果',
        width: '90px',
        render: (log) => (
          <StatusTag tone={log.ok ? 'green' : 'red'} dot>
            {log.ok ? '成功' : `拦截 ${log.status || ''}`}
          </StatusTag>
        ),
        csvValue: (log) => String(log.status),
      },
      {
        key: 'path',
        title: '接口路径 / 说明',
        render: (log) => (
          <div className="max-w-[360px]">
            <div className="truncate font-mono text-[12px] font-medium text-black/85">
              <span className="mr-1.5 text-black/45">{log.method}</span>
              {log.path}
            </div>
            {log.errorMessage && (
              <div className="mt-0.5 truncate text-[11.5px] text-[#cf1322]">{log.errorMessage}</div>
            )}
          </div>
        ),
        csvValue: (log) => `${log.method} ${log.path}`,
      },
      {
        key: 'duration',
        title: '响应耗时',
        width: '95px',
        align: 'right',
        render: (log) => (
          <span className="font-mono text-[12px] text-black/65">{log.durationMs.toFixed(1)} ms</span>
        ),
        csvValue: (log) => `${log.durationMs.toFixed(1)} ms`,
      },
      {
        key: 'actions',
        title: '操作',
        width: '110px',
        align: 'right',
        render: (log) => (
          <button
            type="button"
            onClick={() => inspectTrace(log.traceId)}
            className={`text-[12.5px] font-medium hover:underline ${
              log.ok ? 'brand-text' : 'text-[#cf1322]'
            }`}
          >
            追踪详情
          </button>
        ),
      },
    ],
    [inspectTrace]
  );

  return (
    <div className="space-y-3.5">
      {/* Row 1: Generic Enterprise Greeting Card */}
      <section className="ant-card p-5">
        <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <div className="flex items-center gap-4">
            <div
              className="flex h-12 w-12 shrink-0 items-center justify-center rounded-full text-[18px] font-bold text-white shadow-xs"
              style={{ backgroundColor: 'var(--brand-primary)' }}
            >
              {(currentUser?.display_name || currentUser?.username || '管').slice(0, 1)}
            </div>
            <div>
              <h1 className="text-[17px] font-semibold text-black/88">
                您好，{currentUser?.display_name || currentUser?.username || '管理员'}，祝您工作顺利！
              </h1>
              <p className="mt-1 text-[13px] text-black/55">
                当前工作单位：
                <strong className="font-medium text-black/80">
                  {currentTenant?.name || '平台管理中心'}
                </strong>
                {rootTenant && rootTenant.id !== currentTenant?.id && (
                  <span>（隶属 {rootTenant.name}）</span>
                )}
                {currentUser?.position_names && currentUser.position_names.length > 0 && (
                  <span> · 岗位：{currentUser.position_names.join('、')}</span>
                )}
                <span> · 数据可见范围：{scopeDisplay.label}</span>
              </p>
            </div>
          </div>

          <Button
            variant="default"
            size="md"
            loading={loading}
            icon={<RefreshCw className="h-3.5 w-3.5" />}
            onClick={() => void loadMetrics()}
            className="self-start sm:self-center"
          >
            刷新总览
          </Button>
        </div>
      </section>

      {/* Row 2: 4 Generic Platform KPI Cards */}
      <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-2 xl:grid-cols-4">
        <div className="ant-card tian-card-hover p-4">
          <div className="flex items-start justify-between">
            <div>
              <div className="text-[13px] text-black/55">租户组织总数</div>
              <div className="mt-2 text-[28px] leading-none font-bold text-black/88">
                {allTenants.length}
              </div>
            </div>
            <div className="flex h-10 w-10 items-center justify-center rounded-[8px] bg-[#e6f4ff] text-[#1677ff]">
              <Building2 className="h-5 w-5" />
            </div>
          </div>
          <div className="mt-3 flex items-center justify-between border-t border-[#f5f5f5] pt-2.5 text-[12px] text-black/55">
            <span>
              {groupCount} 集团 · {subCount} 子公司 · {plantCount} 基地
            </span>
            <button
              type="button"
              onClick={() => navigate('tenants')}
              className="brand-text hover:underline"
            >
              管理 →
            </button>
          </div>
        </div>

        <div className="ant-card tian-card-hover p-4">
          <div className="flex items-start justify-between">
            <div>
              <div className="text-[13px] text-black/55">活跃用户数</div>
              <div className="mt-2 text-[28px] leading-none font-bold text-black/88">
                {usersCount}
              </div>
            </div>
            <div className="flex h-10 w-10 items-center justify-center rounded-[8px] bg-[#f6ffed] text-[#52c41a]">
              <Users className="h-5 w-5" />
            </div>
          </div>
          <div className="mt-3 flex items-center justify-between border-t border-[#f5f5f5] pt-2.5 text-[12px] text-black/55">
            <span>支持全局唯一账号登录</span>
            <button
              type="button"
              onClick={() => navigate('users')}
              className="text-[#389e0d] hover:underline"
            >
              管理 →
            </button>
          </div>
        </div>

        <div className="ant-card tian-card-hover p-4">
          <div className="flex items-start justify-between">
            <div>
              <div className="text-[13px] text-black/55">物理存储分片数</div>
              <div className="mt-2 text-[28px] leading-none font-bold text-black/88">
                {shardCount}
              </div>
            </div>
            <div className="flex h-10 w-10 items-center justify-center rounded-[8px] bg-[#e6fffb] text-[#13c2c2]">
              <Database className="h-5 w-5" />
            </div>
          </div>
          <div className="mt-3 flex items-center justify-between border-t border-[#f5f5f5] pt-2.5 text-[12px] text-black/55">
            <span>已授权权限点：{snapshot?.action_perms.length ?? 0} 项</span>
            <button
              type="button"
              onClick={() => navigate('simulator')}
              className="text-[#08979c] hover:underline"
            >
              检测 →
            </button>
          </div>
        </div>

        <div className="ant-card tian-card-hover p-4">
          <div className="flex items-start justify-between">
            <div>
              <div className="text-[13px] text-black/55">异常链路 / 拦截数</div>
              <div className="mt-2 text-[28px] leading-none font-bold text-[#cf1322]">
                {Math.max(errorTraces.length, requestLogs.filter((r) => !r.ok).length)}
              </div>
            </div>
            <div className="flex h-10 w-10 items-center justify-center rounded-[8px] bg-[#fff2f0] text-[#ff4d4f]">
              <ShieldAlert className="h-5 w-5" />
            </div>
          </div>
          <div className="mt-3 flex items-center justify-between border-t border-[#f5f5f5] pt-2.5 text-[12px] text-black/55">
            <span>本次会话拦截：{local403Count} 次</span>
            <button
              type="button"
              onClick={() => navigate('traces')}
              className="text-[#cf1322] hover:underline"
            >
              排查 →
            </button>
          </div>
        </div>
      </div>

      {/* Row 3: Quick Shortcuts + Group Overview + Recent Error Traces */}
      <div className="grid grid-cols-1 gap-3.5 lg:grid-cols-12">
        <div className="space-y-3.5 lg:col-span-7">
          <section className="ant-card p-4">
            <h2 className="mb-3 text-[14px] font-semibold text-black/88">通用快捷入口</h2>
            <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-3">
              {QUICK_SHORTCUTS.map((tile) => {
                const Icon = tile.icon;
                return (
                  <button
                    key={tile.route}
                    type="button"
                    onClick={() => navigate(tile.route)}
                    className="flex items-center gap-3 rounded-[6px] border border-[#f0f0f0] bg-[#fafafa]/60 p-3 text-left transition-all hover:border-[#91caff] hover:bg-[#e6f4ff]/35"
                  >
                    <span
                      className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-[6px] ${tile.bg} ${tile.fg}`}
                    >
                      <Icon className="h-4.5 w-4.5" />
                    </span>
                    <div className="min-w-0">
                      <div className="truncate text-[13px] font-semibold text-black/85">
                        {tile.label}
                      </div>
                      <div className="truncate text-[11.5px] text-black/45">{tile.desc}</div>
                    </div>
                  </button>
                );
              })}
            </div>
          </section>

          <section className="ant-card p-4">
            <div className="mb-3 flex items-center justify-between">
              <h2 className="text-[14px] font-semibold text-black/88">集团与下属单位分布</h2>
              <div className="flex items-center gap-2 text-[12px] text-black/50">
                <Clock className="h-3.5 w-3.5" />
                服务平均响应:{' '}
                <strong className="font-mono text-black/85">
                  {latencyStats.avg.toFixed(1)} ms
                </strong>
                <span>·</span>
                P95:{' '}
                <strong className="font-mono text-black/85">
                  {latencyStats.p95.toFixed(1)} ms
                </strong>
              </div>
            </div>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              {groupDistribution.map((g) => {
                const pct = Math.max(
                  15,
                  Math.round((g.count / Math.max(1, allTenants.length)) * 100)
                );
                return (
                  <div
                    key={g.label}
                    className="rounded-[6px] border border-[#f0f0f0] bg-[#fafafa] p-3.5"
                  >
                    <div className="flex items-center justify-between text-[13px]">
                      <span className="font-semibold text-black/88">{g.label}</span>
                      <span className="text-[12px] text-black/55">{g.count} 个单位</span>
                    </div>
                    <div className="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-black/8">
                      <div
                        className="h-full rounded-full"
                        style={{ width: `${pct}%`, backgroundColor: 'var(--brand-primary)' }}
                      />
                    </div>
                    <div className="mt-2.5 flex flex-wrap gap-1">
                      {g.tenants.map((name) => (
                        <StatusTag key={name} tone="default" className="bg-white">
                          {name}
                        </StatusTag>
                      ))}
                    </div>
                  </div>
                );
              })}
            </div>
          </section>
        </div>

        <div className="space-y-3.5 lg:col-span-5">
          <section className="ant-card p-4">
            <div className="mb-3 flex items-center justify-between">
              <h2 className="flex items-center gap-2 text-[14px] font-semibold text-black/88">
                <ShieldAlert className="h-4 w-4 text-[#ff4d4f]" />
                近期异常链路速查
              </h2>
              <button
                type="button"
                onClick={() => navigate('traces')}
                className="brand-text text-[12.5px] hover:underline"
              >
                全部链路 →
              </button>
            </div>
            {errorTraces.length === 0 ? (
              <div className="rounded-[6px] border border-dashed border-[#d9d9d9] px-4 py-8 text-center text-[12.5px] text-black/45">
                系统运行正常，暂无异常调用链路
              </div>
            ) : (
              <div className="space-y-2.5">
                {errorTraces.slice(0, 4).map((tr) => (
                  <div
                    key={tr.trace_id}
                    className="flex items-center justify-between gap-3 rounded-[6px] border border-[#ffccc7] bg-[#fff2f0]/70 px-3 py-2.5 text-[12.5px]"
                  >
                    <div className="min-w-0">
                      <div className="flex items-center gap-2">
                        <span className="truncate font-mono font-semibold text-[#820014]">
                          {tr.root_operation || tr.root_cause_span?.operation || 'HTTP Error'}
                        </span>
                        <StatusTag tone="red">异常</StatusTag>
                      </div>
                      <div className="mt-1 truncate font-mono text-[11px] text-black/50">
                        {tr.trace_id.slice(0, 16)}… · {Number(tr.total_duration_ms || 0).toFixed(1)} ms
                      </div>
                    </div>
                    <button
                      type="button"
                      onClick={() => inspectTrace(tr.trace_id)}
                      className="shrink-0 rounded-[5px] bg-[#ff4d4f] px-2.5 py-1 text-[12px] font-medium text-white hover:bg-[#cf1322]"
                    >
                      定位
                    </button>
                  </div>
                ))}
              </div>
            )}
          </section>

          <section className="ant-card p-4">
            <h2 className="mb-3 text-[14px] font-semibold text-black/88">平台治理快捷项</h2>
            <div className="grid grid-cols-2 gap-2 text-[12.5px]">
              <button
                type="button"
                onClick={() => navigate('positions')}
                className="flex items-center gap-2 rounded-[6px] border border-[#f0f0f0] px-3 py-2 text-left hover:border-[#91caff] hover:bg-[#e6f4ff]/30"
              >
                <Users className="h-4 w-4 text-[#1677ff]" />
                <span>岗位与菜单配置</span>
              </button>
              <button
                type="button"
                onClick={() => navigate('dicts')}
                className="flex items-center gap-2 rounded-[6px] border border-[#f0f0f0] px-3 py-2 text-left hover:border-[#91caff] hover:bg-[#e6f4ff]/30"
              >
                <BookOpen className="h-4 w-4 text-[#13c2c2]" />
                <span>树形字典码表</span>
              </button>
              <button
                type="button"
                onClick={() => navigate('sod-delegations')}
                className="flex items-center gap-2 rounded-[6px] border border-[#f0f0f0] px-3 py-2 text-left hover:border-[#91caff] hover:bg-[#e6f4ff]/30"
              >
                <ShieldAlert className="h-4 w-4 text-[#fa8c16]" />
                <span>互斥规则与代理</span>
              </button>
              <button
                type="button"
                onClick={() => navigate('audit-logs')}
                className="flex items-center gap-2 rounded-[6px] border border-[#f0f0f0] px-3 py-2 text-left hover:border-[#91caff] hover:bg-[#e6f4ff]/30"
              >
                <FileCheck2 className="h-4 w-4 text-[#722ed1]" />
                <span>防篡改审计日志</span>
              </button>
            </div>
          </section>
        </div>
      </div>

      {/* Row 4: Recent Request & Alert Table */}
      <ProTable
        title="近期平台操作与访问拦截记录"
        columns={recentLogColumns}
        data={requestLogs}
        rowKey={(r) => r.id}
        onRefresh={() => void loadMetrics()}
        loading={loading}
        defaultPageSize={10}
        rowClassName={(log) => (log.ok ? '' : 'bg-[#fff2f0]/55')}
        emptyText="尚无操作记录"
        ariaLabel="近期操作与拦截记录表"
      />
    </div>
  );
};
