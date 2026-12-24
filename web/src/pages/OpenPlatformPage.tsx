import React, { useCallback, useEffect, useState } from 'react';
import { Check, Copy, KeyRound, Plus, Power, RefreshCw, RotateCw, Trash2 } from 'lucide-react';
import { ModalDialog } from '../components/ModalDialog';
import { Button } from '../components/ui/Button';
import { StatusTag } from '../components/ui/StatusTag';
import { toast } from '../components/ui/Toast';
import { useApp } from '../context/AppContext';
import { useDict } from '../context/DictContext';
import { apiClient } from '../lib/apiClient';

interface OpenApp {
  app_key: string;
  name: string;
  tenant_id: string;
  allowed_scopes: string[];
  ip_whitelist: string[];
  rate_limit_rpm: number;
  status: string;
}

interface AllowlistSnapshot {
  builtin_paths: string[];
  service_paths: string[];
  dynamic_paths: string[];
  dynamic_prefixes: string[];
}

interface RateLimitSnapshot {
  default_rpm: number;
  overrides: Record<string, number>;
}

export const OpenPlatformPage: React.FC = () => {
  const { session } = useApp();
  const { tDict, getDictOptions } = useDict();
  const activeTenantId = session?.effective_tenant_id || 't_default';
  const scopeOptions = getDictOptions('open_api_scope');

  const [tab, setTab] = useState<'apps' | 'allowlist' | 'ratelimit'>('apps');
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);

  // Apps
  const [apps, setApps] = useState<OpenApp[]>([]);
  const [createOpen, setCreateOpen] = useState(false);
  const [appName, setAppName] = useState('');
  const [appTenant, setAppTenant] = useState(activeTenantId);
  const [appScopes, setAppScopes] = useState<string[]>(['open:forms:read', 'open:iot:ingest']);
  const [appIps, setAppIps] = useState('');
  const [appRpm, setAppRpm] = useState('600');
  const [oneTimeSecret, setOneTimeSecret] = useState<{ key: string; secret: string } | null>(null);
  const [copiedSecret, setCopiedSecret] = useState(false);

  // Allowlist
  const [allowlist, setAllowlist] = useState<AllowlistSnapshot | null>(null);
  const [newPath, setNewPath] = useState('');
  const [newPrefix, setNewPrefix] = useState('');

  // Rate Limits
  const [rateLimits, setRateLimits] = useState<RateLimitSnapshot>({ default_rpm: 1200, overrides: {} });
  const [rlTenant, setRlTenant] = useState(activeTenantId);
  const [rlRpm, setRlRpm] = useState('3000');

  const loadAll = useCallback(async () => {
    setLoading(true);
    try {
      const [aRes, alRes, rlRes] = await Promise.all([
        apiClient.request<OpenApp[]>('/iam-api/api/v1/platform/open-apps'),
        apiClient.request<AllowlistSnapshot>('/iam-api/api/v1/platform/security/allowlist'),
        apiClient.request<RateLimitSnapshot>('/iam-api/api/v1/platform/security/rate-limits'),
      ]);
      setApps(aRes.data || []);
      setAllowlist(alRes.data);
      setRateLimits(rlRes.data || { default_rpm: 1200, overrides: {} });
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const handleCreateApp = async () => {
    if (!appName.trim() || !appTenant.trim()) return;
    setBusy('create-app');
    try {
      const res = await apiClient.request<{ app: OpenApp; app_secret: string }>(
        '/iam-api/api/v1/platform/open-apps',
        {
          method: 'POST',
          body: {
            name: appName.trim(),
            tenant_id: appTenant.trim(),
            allowed_scopes: appScopes,
            ip_whitelist: appIps
              .split(',')
              .map((s) => s.trim())
              .filter(Boolean),
            rate_limit_rpm: Number(appRpm) || 600,
          },
        }
      );
      setCreateOpen(false);
      setAppName('');
      setOneTimeSecret({ key: res.data.app.app_key, secret: res.data.app_secret });
      toast.success('应用已创建');
      await loadAll();
    } finally {
      setBusy(null);
    }
  };

  const handleRotateSecret = async (appKey: string) => {
    setBusy(`rot-${appKey}`);
    try {
      const res = await apiClient.request<{ app_key: string; app_secret: string }>(
        `/iam-api/api/v1/platform/open-apps/${encodeURIComponent(appKey)}/rotate-secret`,
        { method: 'POST' }
      );
      setOneTimeSecret({ key: res.data.app_key, secret: res.data.app_secret });
      toast.success('密钥已轮换');
    } finally {
      setBusy(null);
    }
  };

  const handleToggleApp = async (app: OpenApp) => {
    const next = app.status === 'ACTIVE' ? 'DISABLED' : 'ACTIVE';
    setBusy(`tog-${app.app_key}`);
    try {
      await apiClient.request(
        `/iam-api/api/v1/platform/open-apps/${encodeURIComponent(app.app_key)}/toggle?new_status=${next}`,
        { method: 'POST' }
      );
      await loadAll();
    } finally {
      setBusy(null);
    }
  };

  const handleDeleteApp = async (appKey: string) => {
    setBusy(`del-${appKey}`);
    try {
      await apiClient.request(`/iam-api/api/v1/platform/open-apps/${encodeURIComponent(appKey)}`, {
        method: 'DELETE',
      });
      toast.success('已删除');
      await loadAll();
    } finally {
      setBusy(null);
    }
  };

  const handleSaveAllowlist = async (nextPaths: string[], nextPrefixes: string[]) => {
    setBusy('save-al');
    try {
      const res = await apiClient.request<AllowlistSnapshot>('/iam-api/api/v1/platform/security/allowlist', {
        method: 'PUT',
        body: { dynamic_paths: nextPaths, dynamic_prefixes: nextPrefixes },
      });
      setAllowlist(res.data);
      toast.success('白名单已热更新');
    } finally {
      setBusy(null);
    }
  };

  const handleSaveRateLimit = async () => {
    if (!rlTenant.trim()) return;
    setBusy('save-rl');
    try {
      const res = await apiClient.request<RateLimitSnapshot>('/iam-api/api/v1/platform/security/rate-limits', {
        method: 'PUT',
        body: { tenant_id: rlTenant.trim(), rpm: Number(rlRpm) || 1200 },
      });
      setRateLimits(res.data);
      toast.success('限流配额已生效');
    } finally {
      setBusy(null);
    }
  };

  const handleCopySecret = async () => {
    if (!oneTimeSecret) return;
    await navigator.clipboard.writeText(
      `X-App-Key: ${oneTimeSecret.key}\nAppSecret: ${oneTimeSecret.secret}`
    );
    setCopiedSecret(true);
    window.setTimeout(() => setCopiedSecret(false), 1500);
  };

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-4">
          <h1 className="text-[16px] font-semibold tracking-tight text-slate-900">开放平台与安全</h1>
          <div className="tian-segmented" role="tablist">
            <button type="button" role="tab" data-active={tab === 'apps'} className="tian-seg-btn" onClick={() => setTab('apps')}>
              第三方应用
            </button>
            <button type="button" role="tab" data-active={tab === 'allowlist'} className="tian-seg-btn" onClick={() => setTab('allowlist')}>
              免鉴权白名单
            </button>
            <button type="button" role="tab" data-active={tab === 'ratelimit'} className="tian-seg-btn" onClick={() => setTab('ratelimit')}>
              租户限流
            </button>
          </div>
        </div>
        <div className="flex items-center gap-2">
          {tab === 'apps' && (
            <Button variant="primary" icon={<Plus className="h-3.5 w-3.5" />} onClick={() => setCreateOpen(true)}>
              创建应用
            </Button>
          )}
          <Button icon={<RefreshCw className="h-3.5 w-3.5" />} loading={loading} onClick={loadAll}>
            刷新
          </Button>
        </div>
      </div>

      {tab === 'apps' && (
        <div className="ant-card overflow-hidden">
          <div className="table-wrapper">
            <table className="tian-table">
              <thead>
                <tr>
                  <th>应用名称</th>
                  <th>AppKey</th>
                  <th>绑定租户</th>
                  <th>开放权限</th>
                  <th>RPM 配额</th>
                  <th>状态</th>
                  <th>操作</th>
                </tr>
              </thead>
              <tbody>
                {apps.length === 0 ? (
                  <tr>
                    <td colSpan={7} className="py-10 text-center text-slate-400">
                      暂无数据
                    </td>
                  </tr>
                ) : (
                  apps.map((a) => {
                    const st = tDict('open_app_status', a.status);
                    return (
                      <tr key={a.app_key}>
                        <td className="font-medium">{a.name}</td>
                        <td className="font-mono text-xs text-slate-600">{a.app_key}</td>
                        <td className="font-mono text-xs">{a.tenant_id}</td>
                        <td>
                          <div className="flex flex-wrap gap-1">
                            {a.allowed_scopes.map((sc) => {
                              const d = tDict('open_api_scope', sc);
                              return (
                                <StatusTag key={sc} tone={d.tone}>
                                  {d.label}
                                </StatusTag>
                              );
                            })}
                          </div>
                        </td>
                        <td className="font-mono">{a.rate_limit_rpm}</td>
                        <td>
                          <StatusTag tone={st.tone} dot>
                            {st.label}
                          </StatusTag>
                        </td>
                        <td>
                          <div className="flex gap-1.5">
                            <Button
                              size="sm"
                              icon={<RotateCw className="h-3 w-3" />}
                              loading={busy === `rot-${a.app_key}`}
                              onClick={() => handleRotateSecret(a.app_key)}
                            >
                              轮换密钥
                            </Button>
                            <Button
                              size="sm"
                              icon={<Power className="h-3 w-3" />}
                              loading={busy === `tog-${a.app_key}`}
                              onClick={() => handleToggleApp(a)}
                            >
                              {a.status === 'ACTIVE' ? '停用' : '启用'}
                            </Button>
                            <Button
                              size="sm"
                              variant="danger"
                              icon={<Trash2 className="h-3 w-3" />}
                              loading={busy === `del-${a.app_key}`}
                              onClick={() => handleDeleteApp(a.app_key)}
                            />
                          </div>
                        </td>
                      </tr>
                    );
                  })
                )}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {tab === 'allowlist' && allowlist && (
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
          <div className="ant-card space-y-3 p-5 text-xs">
            <div className="text-[13px] font-semibold text-slate-900">动态精确路径白名单</div>
            <div className="flex gap-2">
              <input
                className="ant-input flex-1 font-mono"
                placeholder="/api/v1/webhooks/erp"
                value={newPath}
                onChange={(e) => setNewPath(e.target.value)}
              />
              <Button
                variant="primary"
                loading={busy === 'save-al'}
                onClick={() => {
                  if (!newPath.trim()) return;
                  void handleSaveAllowlist(
                    [...allowlist.dynamic_paths, newPath.trim()],
                    allowlist.dynamic_prefixes
                  );
                  setNewPath('');
                }}
              >
                添加
              </Button>
            </div>
            <div className="space-y-1.5">
              {allowlist.dynamic_paths.length === 0 ? (
                <div className="py-4 text-center text-slate-400">暂无自定义路径</div>
              ) : (
                allowlist.dynamic_paths.map((p) => (
                  <div key={p} className="flex items-center justify-between rounded border border-slate-200 px-3 py-1.5 font-mono">
                    <span>{p}</span>
                    <button
                      type="button"
                      className="text-rose-500 hover:underline"
                      onClick={() =>
                        void handleSaveAllowlist(
                          allowlist.dynamic_paths.filter((x) => x !== p),
                          allowlist.dynamic_prefixes
                        )
                      }
                    >
                      移除
                    </button>
                  </div>
                ))
              )}
            </div>
          </div>

          <div className="ant-card space-y-3 p-5 text-xs">
            <div className="text-[13px] font-semibold text-slate-900">动态前缀白名单 & 内置放行</div>
            <div className="flex gap-2">
              <input
                className="ant-input flex-1 font-mono"
                placeholder="/public/"
                value={newPrefix}
                onChange={(e) => setNewPrefix(e.target.value)}
              />
              <Button
                variant="primary"
                loading={busy === 'save-al'}
                onClick={() => {
                  if (!newPrefix.trim()) return;
                  void handleSaveAllowlist(allowlist.dynamic_paths, [
                    ...allowlist.dynamic_prefixes,
                    newPrefix.trim(),
                  ]);
                  setNewPrefix('');
                }}
              >
                添加
              </Button>
            </div>
            <div className="flex flex-wrap gap-1.5 pt-1">
              {allowlist.dynamic_prefixes.map((pr) => (
                <StatusTag key={pr} tone="blue" mono>
                  {pr}
                </StatusTag>
              ))}
              {allowlist.builtin_paths.map((bp) => (
                <StatusTag key={bp} tone="default" mono>
                  {bp}
                </StatusTag>
              ))}
            </div>
          </div>
        </div>
      )}

      {tab === 'ratelimit' && (
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
          <div className="ant-card space-y-3 p-5 text-xs lg:col-span-5">
            <div className="text-[13px] font-semibold text-slate-900">租户配额设置（默认 {rateLimits.default_rpm} RPM）</div>
            <label className="block">
              <span className="tian-required mb-1 block text-slate-600">租户 ID</span>
              <input className="ant-input w-full font-mono" value={rlTenant} onChange={(e) => setRlTenant(e.target.value)} />
            </label>
            <label className="block">
              <span className="tian-required mb-1 block text-slate-600">每分钟请求上限（RPM）</span>
              <input className="ant-input w-full font-mono" value={rlRpm} onChange={(e) => setRlRpm(e.target.value)} />
            </label>
            <Button variant="primary" loading={busy === 'save-rl'} onClick={handleSaveRateLimit}>
              保存
            </Button>
          </div>

          <div className="ant-card overflow-hidden lg:col-span-7">
            <div className="table-wrapper">
              <table className="tian-table">
                <thead>
                  <tr>
                    <th>租户 ID</th>
                    <th>自定义 RPM 上限</th>
                  </tr>
                </thead>
                <tbody>
                  {Object.keys(rateLimits.overrides).length === 0 ? (
                    <tr>
                      <td colSpan={2} className="py-10 text-center text-slate-400">
                        暂无自定义覆盖
                      </td>
                    </tr>
                  ) : (
                    Object.entries(rateLimits.overrides).map(([tid, rpm]) => (
                      <tr key={tid}>
                        <td className="font-mono font-medium">{tid}</td>
                        <td className="font-mono">{rpm}</td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}

      <ModalDialog open={createOpen} onClose={() => setCreateOpen(false)} title="创建第三方应用">
        <div className="space-y-3 text-xs">
          <div className="grid grid-cols-2 gap-3">
            <label className="block">
              <span className="tian-required mb-1 block text-slate-600">应用名称</span>
              <input className="ant-input w-full" value={appName} onChange={(e) => setAppName(e.target.value)} />
            </label>
            <label className="block">
              <span className="tian-required mb-1 block text-slate-600">绑定租户</span>
              <input className="ant-input w-full font-mono" value={appTenant} onChange={(e) => setAppTenant(e.target.value)} />
            </label>
          </div>
          <div>
            <span className="mb-1.5 block text-slate-600">开放权限范围</span>
            <div className="flex flex-wrap gap-2">
              {scopeOptions.map((opt) => {
                const checked = appScopes.includes(opt.value);
                return (
                  <label key={opt.value} className="inline-flex cursor-pointer items-center gap-1.5 rounded border border-slate-200 px-2.5 py-1">
                    <input
                      type="checkbox"
                      checked={checked}
                      onChange={() =>
                        setAppScopes((prev) =>
                          checked ? prev.filter((x) => x !== opt.value) : [...prev, opt.value]
                        )
                      }
                    />
                    <span>{opt.label}</span>
                  </label>
                );
              })}
            </div>
          </div>
          <div className="grid grid-cols-2 gap-3">
            <label className="block">
              <span className="mb-1 block text-slate-600">IP 白名单（逗号分隔）</span>
              <input className="ant-input w-full font-mono" value={appIps} onChange={(e) => setAppIps(e.target.value)} placeholder="留空不限制" />
            </label>
            <label className="block">
              <span className="mb-1 block text-slate-600">限流配额（RPM）</span>
              <input className="ant-input w-full font-mono" value={appRpm} onChange={(e) => setAppRpm(e.target.value)} />
            </label>
          </div>
          <div className="flex justify-end gap-2 pt-2">
            <Button onClick={() => setCreateOpen(false)}>取消</Button>
            <Button variant="primary" loading={busy === 'create-app'} onClick={handleCreateApp}>
              创建
            </Button>
          </div>
        </div>
      </ModalDialog>

      <ModalDialog open={oneTimeSecret !== null} onClose={() => setOneTimeSecret(null)} title="应用凭证（仅展示一次）">
        {oneTimeSecret && (
          <div className="space-y-3 text-xs">
            <div className="rounded-md bg-slate-950 p-3.5 font-mono text-slate-100">
              <div>AppKey: {oneTimeSecret.key}</div>
              <div className="mt-1 text-emerald-300">AppSecret: {oneTimeSecret.secret}</div>
            </div>
            <div className="flex justify-end gap-2">
              <Button
                icon={copiedSecret ? <Check className="h-3.5 w-3.5 text-emerald-600" /> : <Copy className="h-3.5 w-3.5" />}
                onClick={handleCopySecret}
              >
                {copiedSecret ? '已复制' : '复制凭证'}
              </Button>
              <Button variant="primary" icon={<KeyRound className="h-3.5 w-3.5" />} onClick={() => setOneTimeSecret(null)}>
                我已保存
              </Button>
            </div>
          </div>
        )}
      </ModalDialog>
    </div>
  );
};
