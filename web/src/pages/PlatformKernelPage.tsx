import React, { useCallback, useEffect, useState } from 'react';
import { Database, Layers, Plus, Power, Puzzle, RefreshCw, RotateCcw } from 'lucide-react';
import { ModalDialog } from '../components/ModalDialog';
import { Button } from '../components/ui/Button';
import { StatusTag } from '../components/ui/StatusTag';
import { useApp } from '../context/AppContext';
import { apiClient } from '../lib/apiClient';

interface ConfigEntry {
  namespace: string;
  key: string;
  scope: 'GLOBAL' | 'SERVICE' | 'TENANT';
  scope_id: string;
  value: unknown;
  version: number;
  updated_by: string;
  reason: string;
  updated_at: string;
}

interface StoragePolicy {
  tenant_id: string;
  root_tenant_id: string;
  isolation_mode: 'SHARED_TABLE_RLS' | 'SHARED_DB_TABLE_SHARD' | 'DEDICATED_DB';
  shard_key: string;
  schema_name?: string | null;
  migration_state: 'ACTIVE' | 'DUAL_WRITE' | 'VERIFY' | 'CUTOVER';
  target_shard_key?: string | null;
  version: number;
}

interface PluginManifest {
  plugin_id: string;
  name: string;
  version: string;
  tier: string;
  description: string;
  status: 'ENABLED' | 'DISABLED' | 'INSTALLED' | 'ERROR';
  permissions: string[];
  routes: Array<{ prefix: string; upstream_service: string; upstream_port: number }>;
}

export const PlatformKernelPage: React.FC = () => {
  const { session } = useApp();
  const activeTenantId = session?.effective_tenant_id || '';
  const rootTenantId = session?.root_tenant_id || activeTenantId;
  const [tab, setTab] = useState<'config' | 'storage' | 'plugins'>('config');
  const [loading, setLoading] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);

  // Config Center state
  const [cfgNs, setCfgNs] = useState('features');
  const [cfgKey, setCfgKey] = useState('ai_copilot');
  const [cfgScope, setCfgScope] = useState<'GLOBAL' | 'SERVICE' | 'TENANT'>('GLOBAL');
  const [cfgScopeId, setCfgScopeId] = useState('global');
  const [cfgValueJson, setCfgValueJson] = useState('{"enabled": true}');
  const [effectiveCfg, setEffectiveCfg] = useState<ConfigEntry | null>(null);

  // Storage Policy state
  const [policies, setPolicies] = useState<StoragePolicy[]>([]);
  const [policyModalOpen, setPolicyModalOpen] = useState(false);
  const [polTenantId, setPolTenantId] = useState('');
  const [polMode, setPolMode] = useState<StoragePolicy['isolation_mode']>('SHARED_TABLE_RLS');
  const [polShard, setPolShard] = useState('default');
  const [polSchema, setPolSchema] = useState('');
  const [polMigration, setPolMigration] = useState<StoragePolicy['migration_state']>('ACTIVE');
  const [polTargetShard, setPolTargetShard] = useState('');

  // Plugins state
  const [plugins, setPlugins] = useState<PluginManifest[]>([]);
  const [pluginModalOpen, setPluginModalOpen] = useState(false);
  const [plId, setPlId] = useState('ai-service');
  const [plName, setPlName] = useState('AI 智能中枢');
  const [plVersion, setPlVersion] = useState('0.2.0');
  const [plPrefix, setPlPrefix] = useState('/ai-api/*');
  const [plUpstream, setPlUpstream] = useState('ai-service');
  const [plPort, setPlPort] = useState('8006');

  const loadStorageAndPlugins = useCallback(async () => {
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
    void loadStorageAndPlugins();
  }, [loadStorageAndPlugins]);

  useEffect(() => {
    if (activeTenantId && !polTenantId) {
      setPolTenantId(activeTenantId);
    }
  }, [activeTenantId, polTenantId]);

  const handleSaveConfig = async () => {
    setNotice(null);
    let parsed: unknown = cfgValueJson;
    try {
      parsed = JSON.parse(cfgValueJson);
    } catch {
      // keep raw string if not JSON
    }
    const res = await apiClient.request<ConfigEntry>('/iam-api/api/v1/platform/config', {
      method: 'PUT',
      body: {
        namespace: cfgNs.trim(),
        key: cfgKey.trim(),
        scope: cfgScope,
        scope_id: cfgScope === 'GLOBAL' ? 'global' : cfgScopeId.trim() || 'global',
        value: parsed,
        reason: 'console hot-reload update',
      },
    });
    setEffectiveCfg(res.data);
    setNotice(`配置 ${res.data.namespace}.${res.data.key} 已热更新至 v${res.data.version}`);
  };

  const handleQueryEffective = async () => {
    setNotice(null);
    const qs = new URLSearchParams({ namespace: cfgNs.trim(), key: cfgKey.trim() });
    if (activeTenantId) qs.set('tenant_id', activeTenantId);
    const res = await apiClient.request<ConfigEntry>(`/iam-api/api/v1/platform/config/effective?${qs.toString()}`);
    setEffectiveCfg(res.data);
  };

  const handleRollbackConfig = async () => {
    if (!effectiveCfg || effectiveCfg.version <= 1) return;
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
    setNotice(`已回滚至 v${effectiveCfg.version - 1}（新版本号 v${res.data.version}）`);
  };

  const handleSavePolicy = async () => {
    await apiClient.request<StoragePolicy>('/iam-api/api/v1/platform/storage-policies', {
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
    setNotice(`租户 ${polTenantId} 存储拓扑策略已热生效`);
    await loadStorageAndPlugins();
  };

  const handleRegisterPlugin = async () => {
    await apiClient.request<PluginManifest>('/iam-api/api/v1/platform/plugins', {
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
    setNotice(`插件 ${plId} 已热注册到微内核`);
    await loadStorageAndPlugins();
  };

  const handleTogglePlugin = async (pl: PluginManifest) => {
    const nextStatus = pl.status === 'ENABLED' ? 'DISABLED' : 'ENABLED';
    await apiClient.request(`/iam-api/api/v1/platform/plugins/${encodeURIComponent(pl.plugin_id)}/status?new_status=${nextStatus}`, {
      method: 'POST',
    });
    setNotice(`插件 ${pl.plugin_id} 状态已切换为 ${nextStatus}`);
    await loadStorageAndPlugins();
  };

  return (
    <div className="space-y-4">
      <div className="ant-card flex flex-wrap items-center justify-between gap-3 p-4">
        <div>
          <h1 className="text-base font-semibold text-black/88">平台微内核中枢（v2）</h1>
          <p className="mt-0.5 text-xs text-black/55">
            三层热加载配置中心 · 动态分库/分表拓扑路由 · L2 业务模块热插拔注册中心
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Button
            variant={tab === 'config' ? 'primary' : 'default'}
            icon={<Layers className="h-3.5 w-3.5" />}
            onClick={() => setTab('config')}
          >
            热加载配置
          </Button>
          <Button
            variant={tab === 'storage' ? 'primary' : 'default'}
            icon={<Database className="h-3.5 w-3.5" />}
            onClick={() => setTab('storage')}
          >
            分库/分表策略
          </Button>
          <Button
            variant={tab === 'plugins' ? 'primary' : 'default'}
            icon={<Puzzle className="h-3.5 w-3.5" />}
            onClick={() => setTab('plugins')}
          >
            热插拔插件
          </Button>
          <Button icon={<RefreshCw className="h-3.5 w-3.5" />} loading={loading} onClick={loadStorageAndPlugins}>
            刷新
          </Button>
        </div>
      </div>

      {notice && (
        <div className="rounded border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs text-emerald-800">
          {notice}
        </div>
      )}

      {tab === 'config' && (
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
          <div className="ant-card space-y-3 p-4">
            <h2 className="text-sm font-medium">发布 / 热更新动态配置</h2>
            <div className="grid grid-cols-2 gap-3">
              <label className="text-xs">
                <span className="tian-required mb-1 block text-black/70">命名空间</span>
                <input className="ant-input w-full" value={cfgNs} onChange={(e) => setCfgNs(e.target.value)} />
              </label>
              <label className="text-xs">
                <span className="tian-required mb-1 block text-black/70">配置 Key</span>
                <input className="ant-input w-full" value={cfgKey} onChange={(e) => setCfgKey(e.target.value)} />
              </label>
              <label className="text-xs">
                <span className="mb-1 block text-black/70">层级作用域</span>
                <select
                  className="ant-input w-full"
                  value={cfgScope}
                  onChange={(e) => setCfgScope(e.target.value as 'GLOBAL' | 'SERVICE' | 'TENANT')}
                >
                  <option value="GLOBAL">GLOBAL（平台全局）</option>
                  <option value="SERVICE">SERVICE（微服务级）</option>
                  <option value="TENANT">TENANT（租户覆盖）</option>
                </select>
              </label>
              <label className="text-xs">
                <span className="mb-1 block text-black/70">作用域标识</span>
                <input
                  className="ant-input w-full"
                  disabled={cfgScope === 'GLOBAL'}
                  value={cfgScope === 'GLOBAL' ? 'global' : cfgScopeId}
                  onChange={(e) => setCfgScopeId(e.target.value)}
                  placeholder="服务名或租户 ID"
                />
              </label>
            </div>
            <label className="block text-xs">
              <span className="tian-required mb-1 block text-black/70">配置值（JSON 或字符串）</span>
              <textarea
                rows={4}
                className="ant-input w-full font-mono text-xs"
                value={cfgValueJson}
                onChange={(e) => setCfgValueJson(e.target.value)}
              />
            </label>
            <div className="flex gap-2">
              <Button variant="primary" onClick={handleSaveConfig}>
                发布并热广播
              </Button>
              <Button onClick={handleQueryEffective}>查询当前生效值</Button>
              {effectiveCfg && effectiveCfg.version > 1 && (
                <Button icon={<RotateCcw className="h-3.5 w-3.5" />} onClick={handleRollbackConfig}>
                  回滚上一版
                </Button>
              )}
            </div>
          </div>

          <div className="ant-card space-y-2 p-4">
            <h2 className="text-sm font-medium">当前生效配置快照</h2>
            {effectiveCfg ? (
              <div className="space-y-2 text-xs">
                <div className="flex items-center gap-2">
                  <StatusTag tone="green">{`v${effectiveCfg.version}`}</StatusTag>
                  <StatusTag tone="blue">{`${effectiveCfg.scope}:${effectiveCfg.scope_id}`}</StatusTag>
                  <span className="text-black/50">更新人：{effectiveCfg.updated_by}</span>
                </div>
                <pre className="overflow-auto rounded bg-slate-950 p-3 font-mono text-xs text-emerald-300">
                  {JSON.stringify(effectiveCfg.value, null, 2)}
                </pre>
              </div>
            ) : (
              <p className="text-xs text-black/45">点击左侧“发布并热广播”或“查询当前生效值”查看生效快照。</p>
            )}
          </div>
        </div>
      )}

      {tab === 'storage' && (
        <div className="ant-card space-y-3 p-4">
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-medium">租户动态分库 / 分表路由策略</h2>
            <Button variant="primary" icon={<Plus className="h-3.5 w-3.5" />} onClick={() => setPolicyModalOpen(true)}>
              配置租户策略
            </Button>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full border-collapse text-left text-xs">
              <thead>
                <tr className="border-b border-black/10 text-black/60">
                  <th className="py-2 pr-3">租户 ID</th>
                  <th className="py-2 pr-3">隔离模式</th>
                  <th className="py-2 pr-3">主分片 Shard</th>
                  <th className="py-2 pr-3">独立 Schema</th>
                  <th className="py-2 pr-3">在线迁移态</th>
                  <th className="py-2">目标分片</th>
                </tr>
              </thead>
              <tbody>
                {policies.length === 0 ? (
                  <tr>
                    <td colSpan={6} className="py-6 text-center text-black/45">
                      暂无自定义租户策略（所有租户默认走 SHARED_TABLE_RLS + default 分片）
                    </td>
                  </tr>
                ) : (
                  policies.map((p) => (
                    <tr key={p.tenant_id} className="border-b border-black/5">
                      <td className="py-2 pr-3 font-mono">{p.tenant_id}</td>
                      <td className="py-2 pr-3">
                        <StatusTag tone={p.isolation_mode === 'DEDICATED_DB' ? 'orange' : 'blue'}>
                          {p.isolation_mode}
                        </StatusTag>
                      </td>
                      <td className="py-2 pr-3 font-mono">{p.shard_key}</td>
                      <td className="py-2 pr-3 font-mono">{p.schema_name || '-'}</td>
                      <td className="py-2 pr-3">
                        <StatusTag tone={p.migration_state === 'DUAL_WRITE' ? 'orange' : 'green'}>
                          {p.migration_state}
                        </StatusTag>
                      </td>
                      <td className="py-2 font-mono">{p.target_shard_key || '-'}</td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {tab === 'plugins' && (
        <div className="ant-card space-y-3 p-4">
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-medium">L2 垂直业务模块热插拔中心</h2>
            <Button variant="primary" icon={<Plus className="h-3.5 w-3.5" />} onClick={() => setPluginModalOpen(true)}>
              热注册插件
            </Button>
          </div>
          <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
            {plugins.length === 0 ? (
              <p className="text-xs text-black/45">暂无已注册插件，点击“热注册插件”动态挂载业务模块。</p>
            ) : (
              plugins.map((pl) => (
                <div key={pl.plugin_id} className="rounded border border-black/10 p-3 text-xs">
                  <div className="flex items-center justify-between">
                    <div>
                      <span className="font-semibold text-black/88">{pl.name}</span>
                      <span className="ml-2 font-mono text-black/50">
                        {pl.plugin_id}@{pl.version}
                      </span>
                    </div>
                    <div className="flex items-center gap-2">
                      <StatusTag tone={pl.status === 'ENABLED' ? 'green' : 'default'}>
                        {pl.status}
                      </StatusTag>
                      <Button
                        size="sm"
                        icon={<Power className="h-3 w-3" />}
                        onClick={() => handleTogglePlugin(pl)}
                      >
                        {pl.status === 'ENABLED' ? '停用' : '启用'}
                      </Button>
                    </div>
                  </div>
                  <div className="mt-2 text-black/60">
                    路由：{pl.routes.map((r) => `${r.prefix} -> ${r.upstream_service}:${r.upstream_port}`).join(', ') || '无'}
                  </div>
                </div>
              ))
            )}
          </div>
        </div>
      )}

      <ModalDialog open={policyModalOpen} onClose={() => setPolicyModalOpen(false)} title="配置租户动态分库/分表策略">
        <div className="space-y-3 text-xs">
          <label className="block">
            <span className="tian-required mb-1 block">租户 ID</span>
            <input className="ant-input w-full" value={polTenantId} onChange={(e) => setPolTenantId(e.target.value)} />
          </label>
          <label className="block">
            <span className="tian-required mb-1 block">隔离模式</span>
            <select
              className="ant-input w-full"
              value={polMode}
              onChange={(e) => setPolMode(e.target.value as StoragePolicy['isolation_mode'])}
            >
              <option value="SHARED_TABLE_RLS">SHARED_TABLE_RLS（共享库共享表 + RLS）</option>
              <option value="SHARED_DB_TABLE_SHARD">SHARED_DB_TABLE_SHARD（共享库独立表/Schema）</option>
              <option value="DEDICATED_DB">DEDICATED_DB（大客户独立物理库）</option>
            </select>
          </label>
          <div className="grid grid-cols-2 gap-3">
            <label className="block">
              <span className="mb-1 block">主分片 Shard Key</span>
              <input className="ant-input w-full" value={polShard} onChange={(e) => setPolShard(e.target.value)} />
            </label>
            <label className="block">
              <span className="mb-1 block">Schema 名称（分表模式）</span>
              <input className="ant-input w-full" value={polSchema} onChange={(e) => setPolSchema(e.target.value)} />
            </label>
          </div>
          <div className="grid grid-cols-2 gap-3">
            <label className="block">
              <span className="mb-1 block">在线迁移状态</span>
              <select
                className="ant-input w-full"
                value={polMigration}
                onChange={(e) => setPolMigration(e.target.value as StoragePolicy['migration_state'])}
              >
                <option value="ACTIVE">ACTIVE</option>
                <option value="DUAL_WRITE">DUAL_WRITE（双写迁移中）</option>
                <option value="VERIFY">VERIFY（校验对账）</option>
                <option value="CUTOVER">CUTOVER（切流完成）</option>
              </select>
            </label>
            <label className="block">
              <span className="mb-1 block">目标分片（迁移时）</span>
              <input className="ant-input w-full" value={polTargetShard} onChange={(e) => setPolTargetShard(e.target.value)} />
            </label>
          </div>
          <div className="flex justify-end gap-2 pt-2">
            <Button onClick={() => setPolicyModalOpen(false)}>取消</Button>
            <Button variant="primary" onClick={handleSavePolicy}>
              保存并热生效
            </Button>
          </div>
        </div>
      </ModalDialog>

      <ModalDialog open={pluginModalOpen} onClose={() => setPluginModalOpen(false)} title="热注册 L2 业务模块插件">
        <div className="space-y-3 text-xs">
          <div className="grid grid-cols-2 gap-3">
            <label className="block">
              <span className="tian-required mb-1 block">插件 ID</span>
              <input className="ant-input w-full" value={plId} onChange={(e) => setPlId(e.target.value)} />
            </label>
            <label className="block">
              <span className="tian-required mb-1 block">插件名称</span>
              <input className="ant-input w-full" value={plName} onChange={(e) => setPlName(e.target.value)} />
            </label>
          </div>
          <div className="grid grid-cols-3 gap-3">
            <label className="block">
              <span className="mb-1 block">版本</span>
              <input className="ant-input w-full" value={plVersion} onChange={(e) => setPlVersion(e.target.value)} />
            </label>
            <label className="block">
              <span className="mb-1 block">路由前缀</span>
              <input className="ant-input w-full" value={plPrefix} onChange={(e) => setPlPrefix(e.target.value)} />
            </label>
            <label className="block">
              <span className="mb-1 block">上游端口</span>
              <input className="ant-input w-full" value={plPort} onChange={(e) => setPlPort(e.target.value)} />
            </label>
          </div>
          <label className="block">
            <span className="mb-1 block">上游服务名</span>
            <input className="ant-input w-full" value={plUpstream} onChange={(e) => setPlUpstream(e.target.value)} />
          </label>
          <div className="flex justify-end gap-2 pt-2">
            <Button onClick={() => setPluginModalOpen(false)}>取消</Button>
            <Button variant="primary" onClick={handleRegisterPlugin}>
              注册并启用
            </Button>
          </div>
        </div>
      </ModalDialog>
    </div>
  );
};
