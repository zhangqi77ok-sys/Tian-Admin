import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { Check, Copy, Plus, Power, RefreshCw, RotateCcw, Search } from 'lucide-react';
import { ModalDialog } from '../components/ModalDialog';
import { Button } from '../components/ui/Button';
import { StatusTag } from '../components/ui/StatusTag';
import { toast } from '../components/ui/Toast';
import { useApp } from '../context/AppContext';
import { useDict } from '../context/DictContext';
import { apiClient } from '../lib/apiClient';

interface ConfigEntry {
  namespace: string;
  key: string;
  scope: string;
  scope_id: string;
  value: unknown;
  version: number;
  updated_by: string;
}

interface StoragePolicy {
  tenant_id: string;
  root_tenant_id: string;
  isolation_mode: string;
  shard_key: string;
  schema_name?: string | null;
  migration_state: string;
  target_shard_key?: string | null;
}

interface PluginManifest {
  plugin_id: string;
  name: string;
  version: string;
  status: string;
  routes: Array<{ prefix: string; upstream_service: string; upstream_port: number }>;
}

export const PlatformKernelPage: React.FC = () => {
  const { session } = useApp();
  const { tDict, getDictOptions } = useDict();
  const activeTenantId = session?.effective_tenant_id || '';
  const rootTenantId = session?.root_tenant_id || activeTenantId;

  const scopeOptions = getDictOptions('config_scope');
  const isolationOptions = getDictOptions('storage_isolation_mode');
  const migrationOptions = getDictOptions('storage_migration_state');

  const [tab, setTab] = useState<'config' | 'storage' | 'plugins'>('config');
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const [keyword, setKeyword] = useState('');

  // Config
  const [cfgNs, setCfgNs] = useState('features');
  const [cfgKey, setCfgKey] = useState('ai_copilot');
  const [cfgScope, setCfgScope] = useState('GLOBAL');
  const [cfgScopeId, setCfgScopeId] = useState('global');
  const [cfgValueJson, setCfgValueJson] = useState('{"enabled": true}');
  const [effectiveCfg, setEffectiveCfg] = useState<ConfigEntry | null>(null);

  // Storage Policies
  const [policies, setPolicies] = useState<StoragePolicy[]>([]);
  const [policyModalOpen, setPolicyModalOpen] = useState(false);
  const [polTenantId, setPolTenantId] = useState('');
  const [polMode, setPolMode] = useState('SHARED_TABLE_RLS');
  const [polShard, setPolShard] = useState('default');
  const [polSchema, setPolSchema] = useState('');
  const [polMigration, setPolMigration] = useState('ACTIVE');
  const [polTargetShard, setPolTargetShard] = useState('');

  // Plugins
  const [plugins, setPlugins] = useState<PluginManifest[]>([]);
  const [pluginModalOpen, setPluginModalOpen] = useState(false);
  const [plId, setPlId] = useState('ai-service');
  const [plName, setPlName] = useState('AI 智能中枢');
  const [plVersion, setPlVersion] = useState('0.2.0');
  const [plPrefix, setPlPrefix] = useState('/ai-api/*');
  const [plUpstream, setPlUpstream] = useState('ai-service');
  const [plPort, setPlPort] = useState('8006');

  const loadData = useCallback(async () => {
    setLoading(true);
    try {
      const [polRes, plRes] = await Promise.all([
        apiClient.request<StoragePolicy[]>('/iam-api/api/v1/platform/storage-policies'),
        apiClient.request<PluginManifest[]>('/iam-api/api/v1/platform/plugins'),
      ]);
      setPolicies(polRes.data || []);
      setPlugins(plRes.data || []);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  useEffect(() => {
    if (activeTenantId && !polTenantId) setPolTenantId(activeTenantId);
  }, [activeTenantId, polTenantId]);

  const filteredPolicies = useMemo(() => {
    const kw = keyword.trim().toLowerCase();
    return kw
      ? policies.filter((p) => p.tenant_id.toLowerCase().includes(kw) || p.shard_key.toLowerCase().includes(kw))
      : policies;
  }, [policies, keyword]);

  const filteredPlugins = useMemo(() => {
    const kw = keyword.trim().toLowerCase();
    return kw
      ? plugins.filter((p) => p.plugin_id.toLowerCase().includes(kw) || p.name.toLowerCase().includes(kw))
      : plugins;
  }, [plugins, keyword]);

  const handleSaveConfig = async () => {
    if (!cfgNs.trim() || !cfgKey.trim()) return;
    setBusy('save-cfg');
    try {
      let parsed: unknown = cfgValueJson;
      try {
        parsed = JSON.parse(cfgValueJson);
      } catch {
        // plain string
      }
      const res = await apiClient.request<ConfigEntry>('/iam-api/api/v1/platform/config', {
        method: 'PUT',
        body: {
          namespace: cfgNs.trim(),
          key: cfgKey.trim(),
          scope: cfgScope,
          scope_id: cfgScope === 'GLOBAL' ? 'global' : cfgScopeId.trim() || 'global',
          value: parsed,
        },
      });
      setEffectiveCfg(res.data);
      toast.success(`已发布 v${res.data.version}`);
    } finally {
      setBusy(null);
    }
  };

  const handleQueryConfig = async () => {
    setBusy('query-cfg');
    try {
      const qs = new URLSearchParams({ namespace: cfgNs.trim(), key: cfgKey.trim() });
      if (activeTenantId) qs.set('tenant_id', activeTenantId);
      const res = await apiClient.request<ConfigEntry>(
        `/iam-api/api/v1/platform/config/effective?${qs.toString()}`
      );
      setEffectiveCfg(res.data);
    } finally {
      setBusy(null);
    }
  };

  const handleRollback = async () => {
    if (!effectiveCfg || effectiveCfg.version <= 1) return;
    setBusy('rollback');
    try {
      const res = await apiClient.request<ConfigEntry>('/iam-api/api/v1/platform/config/rollback', {
        method: 'POST',
        body: {
          namespace: effectiveCfg.namespace,
          key: effectiveCfg.key,
          target_version: effectiveCfg.version - 1,
          scope: effectiveCfg.scope,
          scope_id: effectiveCfg.scope_id,
        },
      });
      setEffectiveCfg(res.data);
      toast.success(`已回滚至 v${res.data.version}`);
    } finally {
      setBusy(null);
    }
  };

  const handleCopy = async () => {
    if (!effectiveCfg) return;
    await navigator.clipboard.writeText(JSON.stringify(effectiveCfg.value, null, 2));
    setCopied(true);
    window.setTimeout(() => setCopied(false), 1500);
  };

  const handleSavePolicy = async () => {
    if (!polTenantId.trim()) return;
    setBusy('save-pol');
    try {
      await apiClient.request('/iam-api/api/v1/platform/storage-policies', {
        method: 'PUT',
        body: {
          tenant_id: polTenantId.trim(),
          root_tenant_id: rootTenantId || polTenantId.trim(),
          isolation_mode: polMode,
          shard_key: polShard.trim() || 'default',
          schema_name: polSchema.trim() || null,
          migration_state: polMigration,
          target_shard_key: polTargetShard.trim() || null,
        },
      });
      setPolicyModalOpen(false);
      toast.success('存储策略已保存');
      await loadData();
    } finally {
      setBusy(null);
    }
  };

  const handleRegisterPlugin = async () => {
    if (!plId.trim() || !plName.trim()) return;
    setBusy('reg-pl');
    try {
      await apiClient.request('/iam-api/api/v1/platform/plugins', {
        method: 'POST',
        body: {
          plugin_id: plId.trim(),
          name: plName.trim(),
          version: plVersion.trim() || '1.0.0',
          tier: 'L2_MODULE',
          routes: [
            {
              prefix: plPrefix.trim(),
              upstream_service: plUpstream.trim(),
              upstream_port: Number(plPort) || 8000,
            },
          ],
          menus: [],
          permissions: [`${plId.trim()}:view`],
        },
      });
      setPluginModalOpen(false);
      toast.success('插件已注册');
      await loadData();
    } finally {
      setBusy(null);
    }
  };

  const handleTogglePlugin = async (pl: PluginManifest) => {
    const next = pl.status === 'ENABLED' ? 'DISABLED' : 'ENABLED';
    setBusy(`pl-${pl.plugin_id}`);
    try {
      await apiClient.request(
        `/iam-api/api/v1/platform/plugins/${encodeURIComponent(pl.plugin_id)}/status?new_status=${next}`,
        { method: 'POST' }
      );
      await loadData();
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="space-y-4">
      {/* Level 1: Page Bar */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-4">
          <h1 className="text-[16px] font-semibold tracking-tight text-slate-900">平台内核</h1>
          <div className="tian-segmented" role="tablist">
            <button type="button" role="tab" data-active={tab === 'config'} className="tian-seg-btn" onClick={() => setTab('config')}>
              动态配置
            </button>
            <button type="button" role="tab" data-active={tab === 'storage'} className="tian-seg-btn" onClick={() => setTab('storage')}>
              分库分表
            </button>
            <button type="button" role="tab" data-active={tab === 'plugins'} className="tian-seg-btn" onClick={() => setTab('plugins')}>
              模块插件
            </button>
          </div>
        </div>

        <div className="flex items-center gap-2">
          {tab !== 'config' && (
            <div className="relative">
              <Search className="pointer-events-none absolute top-1/2 left-2.5 h-3.5 w-3.5 -translate-y-1/2 text-slate-400" />
              <input
                className="ant-input w-48 pl-8 text-xs"
                placeholder="搜索"
                value={keyword}
                onChange={(e) => setKeyword(e.target.value)}
              />
            </div>
          )}
          {tab === 'storage' && (
            <Button variant="primary" icon={<Plus className="h-3.5 w-3.5" />} onClick={() => setPolicyModalOpen(true)}>
              新增策略
            </Button>
          )}
          {tab === 'plugins' && (
            <Button variant="primary" icon={<Plus className="h-3.5 w-3.5" />} onClick={() => setPluginModalOpen(true)}>
              注册插件
            </Button>
          )}
          <Button icon={<RefreshCw className="h-3.5 w-3.5" />} loading={loading} onClick={loadData}>
            刷新
          </Button>
        </div>
      </div>

      {/* Level 2: Main Surface */}
      {tab === 'config' && (
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
          <div className="ant-card space-y-4 p-5 lg:col-span-7">
            <div className="text-[13px] font-semibold text-slate-900">配置项编辑</div>
            <div className="grid grid-cols-2 gap-3 text-xs">
              <label>
                <span className="tian-required mb-1 block text-slate-600">命名空间</span>
                <input className="ant-input w-full" value={cfgNs} onChange={(e) => setCfgNs(e.target.value)} />
              </label>
              <label>
                <span className="tian-required mb-1 block text-slate-600">配置键</span>
                <input className="ant-input w-full" value={cfgKey} onChange={(e) => setCfgKey(e.target.value)} />
              </label>
              <label>
                <span className="mb-1 block text-slate-600">作用域</span>
                <select className="ant-input w-full" value={cfgScope} onChange={(e) => setCfgScope(e.target.value)}>
                  {scopeOptions.map((o) => (
                    <option key={o.value} value={o.value}>
                      {o.label}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                <span className="mb-1 block text-slate-600">作用域标识</span>
                <input
                  className="ant-input w-full"
                  disabled={cfgScope === 'GLOBAL'}
                  value={cfgScope === 'GLOBAL' ? 'global' : cfgScopeId}
                  onChange={(e) => setCfgScopeId(e.target.value)}
                />
              </label>
            </div>
            <label className="block text-xs">
              <span className="tian-required mb-1 block text-slate-600">配置值</span>
              <textarea
                rows={6}
                className="ant-input w-full font-mono text-xs"
                value={cfgValueJson}
                onChange={(e) => setCfgValueJson(e.target.value)}
              />
            </label>
            <div className="flex items-center gap-2 border-t border-slate-100 pt-3">
              <Button variant="primary" loading={busy === 'save-cfg'} onClick={handleSaveConfig}>
                发布
              </Button>
              <Button loading={busy === 'query-cfg'} onClick={handleQueryConfig}>
                查询生效值
              </Button>
              {effectiveCfg && effectiveCfg.version > 1 && (
                <Button icon={<RotateCcw className="h-3.5 w-3.5" />} loading={busy === 'rollback'} onClick={handleRollback}>
                  回滚
                </Button>
              )}
            </div>
          </div>

          <div className="ant-card flex flex-col p-5 lg:col-span-5">
            <div className="mb-3 flex items-center justify-between">
              <span className="text-[13px] font-semibold text-slate-900">生效快照</span>
              {effectiveCfg && (
                <Button
                  size="sm"
                  icon={copied ? <Check className="h-3.5 w-3.5 text-emerald-600" /> : <Copy className="h-3.5 w-3.5" />}
                  onClick={handleCopy}
                >
                  {copied ? '已复制' : '复制'}
                </Button>
              )}
            </div>
            {effectiveCfg ? (
              <div className="flex flex-1 flex-col gap-3 text-xs">
                <div className="flex items-center gap-2">
                  <StatusTag tone="green" dot>{`v${effectiveCfg.version}`}</StatusTag>
                  {(() => {
                    const s = tDict('config_scope', effectiveCfg.scope);
                    return <StatusTag tone={s.tone}>{`${s.label} · ${effectiveCfg.scope_id}`}</StatusTag>;
                  })()}
                </div>
                <pre className="flex-1 overflow-auto rounded-md bg-slate-950 p-3.5 font-mono text-xs text-slate-100">
                  {JSON.stringify(effectiveCfg.value, null, 2)}
                </pre>
              </div>
            ) : (
              <div className="flex flex-1 items-center justify-center rounded-md border border-dashed border-slate-200 text-xs text-slate-400">
                暂无数据
              </div>
            )}
          </div>
        </div>
      )}

      {tab === 'storage' && (
        <div className="ant-card overflow-hidden">
          <div className="table-wrapper">
            <table className="tian-table">
              <thead>
                <tr>
                  <th>租户 ID</th>
                  <th>隔离模式</th>
                  <th>主分片</th>
                  <th>Schema</th>
                  <th>迁移状态</th>
                  <th>目标分片</th>
                </tr>
              </thead>
              <tbody>
                {filteredPolicies.length === 0 ? (
                  <tr>
                    <td colSpan={6} className="py-10 text-center text-slate-400">
                      暂无数据
                    </td>
                  </tr>
                ) : (
                  filteredPolicies.map((p) => {
                    const iso = tDict('storage_isolation_mode', p.isolation_mode);
                    const mig = tDict('storage_migration_state', p.migration_state);
                    return (
                      <tr key={p.tenant_id}>
                        <td className="font-mono font-medium">{p.tenant_id}</td>
                        <td>
                          <StatusTag tone={iso.tone} dot>
                            {iso.label}
                          </StatusTag>
                        </td>
                        <td className="font-mono">{p.shard_key}</td>
                        <td className="font-mono text-slate-500">{p.schema_name || '-'}</td>
                        <td>
                          <StatusTag tone={mig.tone}>{mig.label}</StatusTag>
                        </td>
                        <td className="font-mono text-slate-500">{p.target_shard_key || '-'}</td>
                      </tr>
                    );
                  })
                )}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {tab === 'plugins' && (
        <div className="ant-card overflow-hidden">
          <div className="table-wrapper">
            <table className="tian-table">
              <thead>
                <tr>
                  <th>插件名称</th>
                  <th>标识</th>
                  <th>版本</th>
                  <th>路由映射</th>
                  <th>状态</th>
                  <th>操作</th>
                </tr>
              </thead>
              <tbody>
                {filteredPlugins.length === 0 ? (
                  <tr>
                    <td colSpan={6} className="py-10 text-center text-slate-400">
                      暂无数据
                    </td>
                  </tr>
                ) : (
                  filteredPlugins.map((pl) => {
                    const st = tDict('plugin_status', pl.status);
                    return (
                      <tr key={pl.plugin_id}>
                        <td className="font-medium">{pl.name}</td>
                        <td className="font-mono text-slate-600">{pl.plugin_id}</td>
                        <td className="font-mono text-slate-500">{pl.version}</td>
                        <td className="font-mono text-xs text-slate-500">
                          {pl.routes.map((r) => `${r.prefix} → ${r.upstream_service}:${r.upstream_port}`).join(', ') || '-'}
                        </td>
                        <td>
                          <StatusTag tone={st.tone} dot>
                            {st.label}
                          </StatusTag>
                        </td>
                        <td>
                          <Button
                            size="sm"
                            icon={<Power className="h-3 w-3" />}
                            loading={busy === `pl-${pl.plugin_id}`}
                            onClick={() => handleTogglePlugin(pl)}
                          >
                            {pl.status === 'ENABLED' ? '停用' : '启用'}
                          </Button>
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

      <ModalDialog open={policyModalOpen} onClose={() => setPolicyModalOpen(false)} title="存储拓扑策略">
        <div className="space-y-3 text-xs">
          <label className="block">
            <span className="tian-required mb-1 block text-slate-600">租户 ID</span>
            <input className="ant-input w-full" value={polTenantId} onChange={(e) => setPolTenantId(e.target.value)} />
          </label>
          <label className="block">
            <span className="tian-required mb-1 block text-slate-600">隔离模式</span>
            <select className="ant-input w-full" value={polMode} onChange={(e) => setPolMode(e.target.value)}>
              {isolationOptions.map((o) => (
                <option key={o.value} value={o.value}>
                  {o.label}
                </option>
              ))}
            </select>
          </label>
          <div className="grid grid-cols-2 gap-3">
            <label className="block">
              <span className="mb-1 block text-slate-600">主分片</span>
              <input className="ant-input w-full" value={polShard} onChange={(e) => setPolShard(e.target.value)} />
            </label>
            <label className="block">
              <span className="mb-1 block text-slate-600">Schema</span>
              <input className="ant-input w-full" value={polSchema} onChange={(e) => setPolSchema(e.target.value)} />
            </label>
          </div>
          <div className="grid grid-cols-2 gap-3">
            <label className="block">
              <span className="mb-1 block text-slate-600">迁移状态</span>
              <select className="ant-input w-full" value={polMigration} onChange={(e) => setPolMigration(e.target.value)}>
                {migrationOptions.map((o) => (
                  <option key={o.value} value={o.value}>
                    {o.label}
                  </option>
                ))}
              </select>
            </label>
            <label className="block">
              <span className="mb-1 block text-slate-600">目标分片</span>
              <input className="ant-input w-full" value={polTargetShard} onChange={(e) => setPolTargetShard(e.target.value)} />
            </label>
          </div>
          <div className="flex justify-end gap-2 pt-2">
            <Button onClick={() => setPolicyModalOpen(false)}>取消</Button>
            <Button variant="primary" loading={busy === 'save-pol'} onClick={handleSavePolicy}>
              保存
            </Button>
          </div>
        </div>
      </ModalDialog>

      <ModalDialog open={pluginModalOpen} onClose={() => setPluginModalOpen(false)} title="注册业务插件">
        <div className="space-y-3 text-xs">
          <div className="grid grid-cols-2 gap-3">
            <label className="block">
              <span className="tian-required mb-1 block text-slate-600">插件 ID</span>
              <input className="ant-input w-full" value={plId} onChange={(e) => setPlId(e.target.value)} />
            </label>
            <label className="block">
              <span className="tian-required mb-1 block text-slate-600">插件名称</span>
              <input className="ant-input w-full" value={plName} onChange={(e) => setPlName(e.target.value)} />
            </label>
          </div>
          <div className="grid grid-cols-3 gap-3">
            <label className="block">
              <span className="mb-1 block text-slate-600">版本</span>
              <input className="ant-input w-full" value={plVersion} onChange={(e) => setPlVersion(e.target.value)} />
            </label>
            <label className="block">
              <span className="mb-1 block text-slate-600">路由前缀</span>
              <input className="ant-input w-full" value={plPrefix} onChange={(e) => setPlPrefix(e.target.value)} />
            </label>
            <label className="block">
              <span className="mb-1 block text-slate-600">端口</span>
              <input className="ant-input w-full" value={plPort} onChange={(e) => setPlPort(e.target.value)} />
            </label>
          </div>
          <label className="block">
            <span className="mb-1 block text-slate-600">上游服务</span>
            <input className="ant-input w-full" value={plUpstream} onChange={(e) => setPlUpstream(e.target.value)} />
          </label>
          <div className="flex justify-end gap-2 pt-2">
            <Button onClick={() => setPluginModalOpen(false)}>取消</Button>
            <Button variant="primary" loading={busy === 'reg-pl'} onClick={handleRegisterPlugin}>
              保存
            </Button>
          </div>
        </div>
      </ModalDialog>
    </div>
  );
};
