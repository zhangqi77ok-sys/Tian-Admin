import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  Blocks,
  Check,
  Copy,
  Database,
  HelpCircle,
  Layers,
  Plus,
  Power,
  RefreshCw,
  RotateCcw,
  Search,
  Settings2,
  Sparkles,
} from 'lucide-react';
import { ModalDialog } from '../components/ModalDialog';
import { Button } from '../components/ui/Button';
import { StatusTag } from '../components/ui/StatusTag';
import { toast } from '../components/ui/Toast';
import { useApp } from '../context/AppContext';
import { useDict } from '../context/DictContext';
import { apiClient } from '../lib/apiClient';
import type { TenantOut } from '../types/api';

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

interface SystemBackendPlugin {
  id: string;
  name: string;
  tier: string;
  version: string;
  description: string;
  enabled: boolean;
  router_count: number;
}

// 常用参数快捷模板：帮助管理员一键填充，无需记忆晦涩的命名空间与 JSON 结构
const CONFIG_PRESETS = [
  {
    title: 'AI 智能助手开关',
    desc: '控制是否向租户开放 AI 问答与自动填单能力',
    namespace: 'features',
    key: 'ai_copilot',
    sample: '{\n  "enabled": true,\n  "daily_limit": 500\n}',
  },
  {
    title: '单文件上传限制',
    desc: '限制附件上传最大体积（MB）与允许扩展名',
    namespace: 'storage',
    key: 'upload_limit',
    sample: '{\n  "max_mb": 20,\n  "allow_types": ["jpg", "png", "pdf", "xlsx"]\n}',
  },
  {
    title: '登录与密码策略',
    desc: '配置最小密码长度、连续输错锁定次数',
    namespace: 'security',
    key: 'password_policy',
    sample: '{\n  "min_length": 8,\n  "max_retry": 5,\n  "lock_minutes": 15\n}',
  },
  {
    title: 'IoT 告警防抖周期',
    desc: '同一设备同指标重复告警的静默间隔（秒）',
    namespace: 'iot',
    key: 'alarm_silence',
    sample: '{\n  "silence_seconds": 300,\n  "notify_webhook": true\n}',
  },
];

// 外部扩展插件模板：一键填入常用微服务路由，降低接入心智负担
const PLUGIN_PRESETS = [
  {
    label: 'AI 智能中枢',
    id: 'ai-service',
    name: 'AI 智能中枢',
    version: '0.3.0',
    prefix: '/ai-api/*',
    upstream: 'ai-service',
    port: '8006',
  },
  {
    label: '物联网接入中心',
    id: 'iot-service',
    name: '物联网接入中心',
    version: '0.3.0',
    prefix: '/iot-api/*',
    upstream: 'iot-service',
    port: '8002',
  },
  {
    label: '分布式任务调度',
    id: 'scheduler-service',
    name: '分布式任务调度',
    version: '0.3.0',
    prefix: '/scheduler-api/*',
    upstream: 'scheduler-service',
    port: '8005',
  },
  {
    label: '行业垂直插件（如 EHS）',
    id: 'ehs-service',
    name: 'EHS 安全生产模块',
    version: '1.0.0',
    prefix: '/ehs-api/*',
    upstream: 'ehs-service',
    port: '8010',
  },
];

const ISOLATION_GUIDE: Record<string, { label: string; desc: string; badge: string }> = {
  SHARED_TABLE_RLS: {
    label: '共享主库（行级隔离）',
    desc: '适合中小客户：与其他租户共享主库，通过 PostgreSQL 行级安全（RLS）严格隔离数据，零额外硬件成本。',
    badge: '默认推荐',
  },
  DEDICATED_SCHEMA: {
    label: '独立 Schema（逻辑隔离）',
    desc: '适合中型集团：同库独立 Schema 空间，便于按客户单独备份与恢复。',
    badge: '中型集团',
  },
  DEDICATED_DB: {
    label: '独享数据库（物理分片）',
    desc: '适合千万级大客户：分配独立数据库实例，性能与合规彻底隔离，支持平滑迁移。',
    badge: '大客户专享',
  },
};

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

  // 基础租户清单：用于下拉选择公司名称与表格翻译，避免用户手动输入 UUID
  const [tenants, setTenants] = useState<TenantOut[]>([]);

  // Tab 1: 系统参数配置
  const [cfgNs, setCfgNs] = useState('features');
  const [cfgKey, setCfgKey] = useState('ai_copilot');
  const [cfgScope, setCfgScope] = useState('GLOBAL');
  const [cfgScopeId, setCfgScopeId] = useState('global');
  const [cfgValueJson, setCfgValueJson] = useState('{\n  "enabled": true,\n  "daily_limit": 500\n}');
  const [effectiveCfg, setEffectiveCfg] = useState<ConfigEntry | null>(null);

  // Tab 2: 大客户存储隔离
  const [policies, setPolicies] = useState<StoragePolicy[]>([]);
  const [policyModalOpen, setPolicyModalOpen] = useState(false);
  const [polTenantId, setPolTenantId] = useState('');
  const [polMode, setPolMode] = useState('SHARED_TABLE_RLS');
  const [polShard, setPolShard] = useState('shard_01');
  const [polSchema, setPolSchema] = useState('');
  const [polMigration, setPolMigration] = useState('ACTIVE');
  const [polTargetShard, setPolTargetShard] = useState('');

  // Tab 3: 功能模块与插件
  const [systemPlugins, setSystemPlugins] = useState<SystemBackendPlugin[]>([]);
  const [plugins, setPlugins] = useState<PluginManifest[]>([]);
  const [pluginModalOpen, setPluginModalOpen] = useState(false);
  const [plId, setPlId] = useState('ai-service');
  const [plName, setPlName] = useState('AI 智能中枢');
  const [plVersion, setPlVersion] = useState('0.3.0');
  const [plPrefix, setPlPrefix] = useState('/ai-api/*');
  const [plUpstream, setPlUpstream] = useState('ai-service');
  const [plPort, setPlPort] = useState('8006');

  const tenantMap = useMemo(() => {
    const m = new Map<string, TenantOut>();
    for (const t of tenants) m.set(t.id, t);
    return m;
  }, [tenants]);

  const loadData = useCallback(async () => {
    setLoading(true);
    try {
      const [polRes, plRes, sysRes, tRes] = await Promise.all([
        apiClient.request<StoragePolicy[]>('/iam-api/api/v1/platform/storage-policies'),
        apiClient.request<PluginManifest[]>('/iam-api/api/v1/platform/plugins'),
        apiClient
          .request<SystemBackendPlugin[]>('/iam-api/api/v1/system/plugins', { silentError: true })
          .catch(() => ({ data: [] as SystemBackendPlugin[] })),
        apiClient
          .request<TenantOut[]>('/iam-api/api/v1/tenants', { silentError: true })
          .catch(() => ({ data: [] as TenantOut[] })),
      ]);
      setPolicies(polRes.data || []);
      setPlugins(plRes.data || []);
      setSystemPlugins(sysRes.data || []);
      setTenants(tRes.data || []);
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
      ? policies.filter((p) => {
          const tName = tenantMap.get(p.tenant_id)?.name?.toLowerCase() || '';
          return (
            p.tenant_id.toLowerCase().includes(kw) ||
            tName.includes(kw) ||
            p.shard_key.toLowerCase().includes(kw)
          );
        })
      : policies;
  }, [policies, keyword, tenantMap]);

  const filteredPlugins = useMemo(() => {
    const kw = keyword.trim().toLowerCase();
    return kw
      ? plugins.filter((p) => p.plugin_id.toLowerCase().includes(kw) || p.name.toLowerCase().includes(kw))
      : plugins;
  }, [plugins, keyword]);

  const applyConfigPreset = async (preset: (typeof CONFIG_PRESETS)[number]) => {
    setCfgNs(preset.namespace);
    setCfgKey(preset.key);
    setCfgValueJson(preset.sample);
    try {
      const qs = new URLSearchParams({ namespace: preset.namespace, key: preset.key });
      if (activeTenantId) qs.set('tenant_id', activeTenantId);
      const res = await apiClient.request<ConfigEntry>(
        `/iam-api/api/v1/platform/config/effective?${qs.toString()}`,
        { silentError: true }
      );
      setEffectiveCfg(res.data);
      if (res.data?.value !== undefined) {
        setCfgValueJson(JSON.stringify(res.data.value, null, 2));
      }
    } catch {
      setEffectiveCfg(null);
    }
  };

  const handleSaveConfig = async () => {
    if (!cfgNs.trim() || !cfgKey.trim()) {
      toast.error('请填写配置分组与参数编码');
      return;
    }
    setBusy('save-cfg');
    try {
      let parsed: unknown = cfgValueJson;
      try {
        parsed = JSON.parse(cfgValueJson);
      } catch {
        // 允许纯文本参数
      }
      const res = await apiClient.request<ConfigEntry>('/iam-api/api/v1/platform/config', {
        method: 'PUT',
        body: {
          namespace: cfgNs.trim(),
          key: cfgKey.trim(),
          scope: cfgScope,
          scope_id: cfgScope === 'GLOBAL' ? 'global' : cfgScopeId.trim() || activeTenantId || 'global',
          value: parsed,
        },
      });
      setEffectiveCfg(res.data);
      toast.success(`参数已热更新并发布至 v${res.data.version}`);
    } finally {
      setBusy(null);
    }
  };

  const handleQueryConfig = async () => {
    if (!cfgNs.trim() || !cfgKey.trim()) return;
    setBusy('query-cfg');
    try {
      const qs = new URLSearchParams({ namespace: cfgNs.trim(), key: cfgKey.trim() });
      if (cfgScope !== 'GLOBAL' && cfgScopeId.trim()) {
        qs.set('tenant_id', cfgScopeId.trim());
      } else if (activeTenantId) {
        qs.set('tenant_id', activeTenantId);
      }
      const res = await apiClient.request<ConfigEntry>(
        `/iam-api/api/v1/platform/config/effective?${qs.toString()}`
      );
      setEffectiveCfg(res.data);
      toast.success(`已获取当前生效版本 v${res.data.version}`);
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
      setCfgValueJson(JSON.stringify(res.data.value, null, 2));
      toast.success(`已回滚至上一版本 v${res.data.version}`);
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

  const openEditPolicy = (p?: StoragePolicy) => {
    if (p) {
      setPolTenantId(p.tenant_id);
      setPolMode(p.isolation_mode);
      setPolShard(p.shard_key);
      setPolSchema(p.schema_name || '');
      setPolMigration(p.migration_state);
      setPolTargetShard(p.target_shard_key || '');
    } else {
      setPolTenantId(tenants[0]?.id || activeTenantId);
      setPolMode('SHARED_TABLE_RLS');
      setPolShard('shard_01');
      setPolSchema('');
      setPolMigration('ACTIVE');
      setPolTargetShard('');
    }
    setPolicyModalOpen(true);
  };

  const handleSavePolicy = async () => {
    if (!polTenantId.trim()) {
      toast.error('请选择目标企业/租户');
      return;
    }
    setBusy('save-pol');
    try {
      const targetTenant = tenantMap.get(polTenantId);
      await apiClient.request('/iam-api/api/v1/platform/storage-policies', {
        method: 'PUT',
        body: {
          tenant_id: polTenantId.trim(),
          root_tenant_id: targetTenant?.root_tenant_id || rootTenantId || polTenantId.trim(),
          isolation_mode: polMode,
          shard_key: polShard.trim() || 'shard_01',
          schema_name: polMode === 'DEDICATED_SCHEMA' ? polSchema.trim() || null : null,
          migration_state: polMigration,
          target_shard_key: polMigration !== 'ACTIVE' ? polTargetShard.trim() || null : null,
        },
      });
      setPolicyModalOpen(false);
      toast.success('租户存储隔离策略已保存');
      await loadData();
    } finally {
      setBusy(null);
    }
  };

  const handleRegisterPlugin = async () => {
    if (!plId.trim() || !plName.trim()) {
      toast.error('请填写插件标识与中文名称');
      return;
    }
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
      toast.success(`插件「${plName.trim()}」已注册`);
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
      toast.success(next === 'ENABLED' ? `已启用「${pl.name}」` : `已停用「${pl.name}」`);
      await loadData();
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="space-y-4">
      {/* 顶部标题与清晰中文页签 */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-4">
          <h1 className="text-[16px] font-semibold tracking-tight text-slate-900">平台配置与插件</h1>
          <div className="tian-segmented" role="tablist">
            <button
              type="button"
              role="tab"
              data-active={tab === 'config'}
              className="tian-seg-btn"
              onClick={() => setTab('config')}
            >
              <Settings2 className="mr-1 inline h-3.5 w-3.5" />
              系统参数配置
            </button>
            <button
              type="button"
              role="tab"
              data-active={tab === 'storage'}
              className="tian-seg-btn"
              onClick={() => setTab('storage')}
            >
              <Database className="mr-1 inline h-3.5 w-3.5" />
              大客户存储隔离
            </button>
            <button
              type="button"
              role="tab"
              data-active={tab === 'plugins'}
              className="tian-seg-btn"
              onClick={() => setTab('plugins')}
            >
              <Blocks className="mr-1 inline h-3.5 w-3.5" />
              功能模块与插件
            </button>
          </div>
        </div>

        <div className="flex items-center gap-2">
          {tab !== 'config' && (
            <div className="relative">
              <Search className="pointer-events-none absolute top-1/2 left-2.5 h-3.5 w-3.5 -translate-y-1/2 text-slate-400" />
              <input
                className="ant-input w-52 pl-8 text-xs"
                placeholder={tab === 'storage' ? '搜索企业名称或分片...' : '搜索插件名称或标识...'}
                value={keyword}
                onChange={(e) => setKeyword(e.target.value)}
              />
            </div>
          )}
          {tab === 'storage' && (
            <Button variant="primary" icon={<Plus className="h-3.5 w-3.5" />} onClick={() => openEditPolicy()}>
              为租户配置存储
            </Button>
          )}
          {tab === 'plugins' && (
            <Button variant="primary" icon={<Plus className="h-3.5 w-3.5" />} onClick={() => setPluginModalOpen(true)}>
              接入扩展插件
            </Button>
          )}
          <Button icon={<RefreshCw className="h-3.5 w-3.5" />} loading={loading} onClick={loadData}>
            刷新
          </Button>
        </div>
      </div>

      {/* ==================== Tab 1: 系统参数配置 ==================== */}
      {tab === 'config' && (
        <div className="space-y-4">
          {/* 场景说明条 */}
          <div className="flex items-start gap-2.5 rounded-lg border border-blue-100 bg-blue-50/60 px-4 py-3 text-xs text-slate-700">
            <HelpCircle className="mt-0.5 h-4 w-4 shrink-0 text-blue-600" />
            <div>
              <span className="font-semibold text-slate-900">什么时候用这里？</span>
              当你需要<strong>不重启服务</strong>就修改系统开关、上传限制、安全阈值或针对某家大客户单独定制参数时，先点下方「常用配置模板」或输入参数名，点「发布热更新」即可立即生效，改错了可一键回滚上一版本。
            </div>
          </div>

          {/* 快捷模板卡片 */}
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4">
            {CONFIG_PRESETS.map((preset) => {
              const active = cfgNs === preset.namespace && cfgKey === preset.key;
              return (
                <button
                  key={`${preset.namespace}.${preset.key}`}
                  type="button"
                  onClick={() => void applyConfigPreset(preset)}
                  className={`rounded-lg border p-3.5 text-left transition ${
                    active
                      ? 'border-[#1677ff] bg-blue-50/50 ring-2 ring-[#1677ff]/15'
                      : 'border-slate-200 bg-white hover:border-blue-300 hover:bg-slate-50/70'
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-xs font-semibold text-slate-900">{preset.title}</span>
                    <Sparkles className={`h-3.5 w-3.5 ${active ? 'text-[#1677ff]' : 'text-slate-400'}`} />
                  </div>
                  <p className="mt-1 line-clamp-2 text-[11px] leading-relaxed text-slate-500">{preset.desc}</p>
                  <div className="mt-2 font-mono text-[10px] text-slate-400">
                    {preset.namespace} / {preset.key}
                  </div>
                </button>
              );
            })}
          </div>

          {/* 编辑区 + 生效预览 */}
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
            <div className="ant-card space-y-4 p-5 lg:col-span-7">
              <div className="flex items-center justify-between">
                <span className="text-[13px] font-semibold text-slate-900">参数配置表单</span>
                <span className="text-[11px] text-slate-400">支持 JSON 对象或纯文本值</span>
              </div>
              <div className="grid grid-cols-1 gap-3 text-xs sm:grid-cols-2">
                <label>
                  <span className="tian-required mb-1 block font-medium text-slate-700">配置分组（Namespace）</span>
                  <input
                    className="ant-input w-full"
                    placeholder="如 features / storage / security"
                    value={cfgNs}
                    onChange={(e) => setCfgNs(e.target.value)}
                  />
                  <span className="mt-1 block text-[11px] text-slate-400">按业务域归类，避免不同模块参数重名</span>
                </label>
                <label>
                  <span className="tian-required mb-1 block font-medium text-slate-700">参数编码（Key）</span>
                  <input
                    className="ant-input w-full"
                    placeholder="如 ai_copilot / upload_limit"
                    value={cfgKey}
                    onChange={(e) => setCfgKey(e.target.value)}
                  />
                  <span className="mt-1 block text-[11px] text-slate-400">程序读取此参数时使用的唯一键名</span>
                </label>
                <label>
                  <span className="mb-1 block font-medium text-slate-700">生效范围</span>
                  <select
                    className="ant-input w-full"
                    value={cfgScope}
                    onChange={(e) => {
                      const next = e.target.value;
                      setCfgScope(next);
                      if (next === 'GLOBAL') setCfgScopeId('global');
                      else if (tenants[0]) setCfgScopeId(tenants[0].id);
                    }}
                  >
                    {scopeOptions.length > 0 ? (
                      scopeOptions.map((o) => (
                        <option key={o.value} value={o.value}>
                          {o.label}
                        </option>
                      ))
                    ) : (
                      <>
                        <option value="GLOBAL">全平台全局默认</option>
                        <option value="TENANT">仅指定租户生效（覆盖全局）</option>
                      </>
                    )}
                  </select>
                </label>
                <label>
                  <span className="mb-1 block font-medium text-slate-700">目标租户 / 范围对象</span>
                  {cfgScope === 'GLOBAL' ? (
                    <input className="ant-input w-full bg-slate-50 text-slate-400" disabled value="全部租户生效（global）" />
                  ) : tenants.length > 0 ? (
                    <select
                      className="ant-input w-full"
                      value={cfgScopeId}
                      onChange={(e) => setCfgScopeId(e.target.value)}
                    >
                      {tenants.map((t) => (
                        <option key={t.id} value={t.id}>
                          {t.name} ({t.code})
                        </option>
                      ))}
                    </select>
                  ) : (
                    <input
                      className="ant-input w-full"
                      placeholder="输入租户 ID"
                      value={cfgScopeId}
                      onChange={(e) => setCfgScopeId(e.target.value)}
                    />
                  )}
                </label>
              </div>
              <label className="block text-xs">
                <span className="tian-required mb-1 block font-medium text-slate-700">参数值内容（JSON 或文本）</span>
                <textarea
                  rows={6}
                  className="ant-input w-full font-mono text-xs"
                  value={cfgValueJson}
                  onChange={(e) => setCfgValueJson(e.target.value)}
                />
              </label>
              <div className="flex flex-wrap items-center gap-2 border-t border-slate-100 pt-3">
                <Button variant="primary" loading={busy === 'save-cfg'} onClick={handleSaveConfig}>
                  发布热更新
                </Button>
                <Button loading={busy === 'query-cfg'} onClick={handleQueryConfig}>
                  查看当前生效值
                </Button>
                {effectiveCfg && effectiveCfg.version > 1 && (
                  <Button
                    icon={<RotateCcw className="h-3.5 w-3.5" />}
                    loading={busy === 'rollback'}
                    onClick={handleRollback}
                  >
                    回滚至 v{effectiveCfg.version - 1}
                  </Button>
                )}
              </div>
            </div>

            <div className="ant-card flex flex-col p-5 lg:col-span-5">
              <div className="mb-3 flex items-center justify-between">
                <span className="text-[13px] font-semibold text-slate-900">当前生效快照</span>
                {effectiveCfg && (
                  <Button
                    size="sm"
                    icon={copied ? <Check className="h-3.5 w-3.5 text-emerald-600" /> : <Copy className="h-3.5 w-3.5" />}
                    onClick={handleCopy}
                  >
                    {copied ? '已复制' : '复制 JSON'}
                  </Button>
                )}
              </div>
              {effectiveCfg ? (
                <div className="flex flex-1 flex-col gap-3 text-xs">
                  <div className="flex flex-wrap items-center gap-2">
                    <StatusTag tone="green" dot>{`当前版本 v${effectiveCfg.version}`}</StatusTag>
                    {(() => {
                      const s = tDict('config_scope', effectiveCfg.scope);
                      const scopeLabel =
                        effectiveCfg.scope === 'GLOBAL'
                          ? '全平台生效'
                          : tenantMap.get(effectiveCfg.scope_id)?.name || effectiveCfg.scope_id;
                      return <StatusTag tone={s.tone}>{`${s.label} · ${scopeLabel}`}</StatusTag>;
                    })()}
                  </div>
                  <pre className="flex-1 overflow-auto rounded-md bg-slate-950 p-3.5 font-mono text-xs text-slate-100">
                    {JSON.stringify(effectiveCfg.value, null, 2)}
                  </pre>
                </div>
              ) : (
                <div className="flex flex-1 flex-col items-center justify-center gap-1.5 rounded-md border border-dashed border-slate-200 p-6 text-center text-xs text-slate-400">
                  <span>点击上方任意快捷模板或「查看当前生效值」</span>
                  <span className="text-[11px]">即可实时查看系统当前正在使用的配置版本</span>
                </div>
              )}
            </div>
          </div>
        </div>
      )}

      {/* ==================== Tab 2: 大客户存储隔离 ==================== */}
      {tab === 'storage' && (
        <div className="space-y-4">
          {/* 3 种隔离模式大白话卡片 */}
          <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
            {Object.entries(ISOLATION_GUIDE).map(([code, item]) => (
              <div key={code} className="ant-card p-4">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-semibold text-slate-900">{item.label}</span>
                  <StatusTag tone={code === 'SHARED_TABLE_RLS' ? 'blue' : code === 'DEDICATED_SCHEMA' ? 'purple' : 'green'}>
                    {item.badge}
                  </StatusTag>
                </div>
                <p className="mt-1.5 text-[11px] leading-relaxed text-slate-500">{item.desc}</p>
              </div>
            ))}
          </div>

          <div className="ant-card overflow-hidden">
            <div className="flex items-center justify-between border-b border-slate-100 px-4 py-3">
              <div className="text-xs font-semibold text-slate-800">
                已配置租户存储路由（{filteredPolicies.length}）
              </div>
              <span className="text-[11px] text-slate-400">未单独配置的租户自动使用默认共享主库 + 行级隔离</span>
            </div>
            <div className="table-wrapper">
              <table className="tian-table">
                <thead>
                  <tr>
                    <th>企业 / 租户名称</th>
                    <th>数据隔离模式</th>
                    <th>所在数据库分片</th>
                    <th>独立 Schema</th>
                    <th>运行 / 迁移状态</th>
                    <th>操作</th>
                  </tr>
                </thead>
                <tbody>
                  {filteredPolicies.length === 0 ? (
                    <tr>
                      <td colSpan={6} className="py-10 text-center text-xs text-slate-400">
                        当前所有租户均使用默认「共享主库 + 行级隔离」，如需为大客户指定独享库请点击右上角「为租户配置存储」
                      </td>
                    </tr>
                  ) : (
                    filteredPolicies.map((p) => {
                      const iso = tDict('storage_isolation_mode', p.isolation_mode);
                      const mig = tDict('storage_migration_state', p.migration_state);
                      const tenantObj = tenantMap.get(p.tenant_id);
                      return (
                        <tr key={p.tenant_id}>
                          <td>
                            <div className="font-medium text-slate-900">{tenantObj?.name || p.tenant_id}</div>
                            {tenantObj && (
                              <div className="font-mono text-[11px] text-slate-400">{tenantObj.code}</div>
                            )}
                          </td>
                          <td>
                            <StatusTag tone={iso.tone} dot>
                              {ISOLATION_GUIDE[p.isolation_mode]?.label || iso.label}
                            </StatusTag>
                          </td>
                          <td className="font-mono text-xs">{p.shard_key}</td>
                          <td className="font-mono text-xs text-slate-500">{p.schema_name || '-'}</td>
                          <td>
                            <StatusTag tone={mig.tone}>{mig.label}</StatusTag>
                            {p.target_shard_key && (
                              <span className="ml-1.5 font-mono text-[11px] text-slate-400">
                                → {p.target_shard_key}
                              </span>
                            )}
                          </td>
                          <td>
                            <Button size="sm" onClick={() => openEditPolicy(p)}>
                              调整策略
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
        </div>
      )}

      {/* ==================== Tab 3: 功能模块与插件 ==================== */}
      {tab === 'plugins' && (
        <div className="space-y-4">
          {/* 区块 A：实时展示已加载的内置核心与中台模块 */}
          <div className="ant-card p-4">
            <div className="mb-3 flex items-center justify-between">
              <div className="flex items-center gap-2">
                <Layers className="h-4 w-4 text-[#1677ff]" />
                <span className="text-[13px] font-semibold text-slate-900">
                  系统内置核心与中台插件（{systemPlugins.length}）
                </span>
              </div>
              <span className="text-[11px] text-slate-400">
                非核心模块可通过部署环境变量 <code className="rounded bg-slate-100 px-1 py-0.5">DISABLED_PLUGINS</code> 按需裁剪
              </span>
            </div>
            {systemPlugins.length === 0 ? (
              <div className="rounded-md border border-dashed border-slate-200 py-6 text-center text-xs text-slate-400">
                暂无已上报内置插件
              </div>
            ) : (
              <div className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-3">
                {systemPlugins.map((sp) => (
                  <div
                    key={sp.id}
                    className="flex flex-col justify-between rounded-lg border border-slate-200 bg-slate-50/40 p-3.5"
                  >
                    <div>
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-xs font-semibold text-slate-900">{sp.name}</span>
                        <StatusTag tone={sp.tier === 'L0_KERNEL' ? 'blue' : 'purple'}>
                          {sp.tier === 'L0_KERNEL' ? '核心底座' : '可选中台'}
                        </StatusTag>
                      </div>
                      <p className="mt-1.5 text-[11px] leading-relaxed text-slate-500">
                        {sp.description || '平台内置功能模块'}
                      </p>
                    </div>
                    <div className="mt-3 flex items-center justify-between border-t border-slate-200/70 pt-2 text-[11px]">
                      <span className="font-mono text-slate-400">
                        {sp.id} · v{sp.version} · {sp.router_count} 组接口
                      </span>
                      <StatusTag tone={sp.enabled ? 'green' : 'default'} dot>
                        {sp.enabled ? '运行中' : '已停用'}
                      </StatusTag>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>

          {/* 区块 B：外部独立微服务扩展插件 */}
          <div className="ant-card overflow-hidden">
            <div className="flex items-center justify-between border-b border-slate-100 px-4 py-3">
              <span className="text-[13px] font-semibold text-slate-900">
                外部微服务扩展插件（{filteredPlugins.length}）
              </span>
              <span className="text-[11px] text-slate-400">
                用于接入独立部署的行业垂直服务（如 IoT、AI、EHS、ERP），支持在线启停
              </span>
            </div>
            <div className="table-wrapper">
              <table className="tian-table">
                <thead>
                  <tr>
                    <th>插件名称</th>
                    <th>插件标识</th>
                    <th>版本</th>
                    <th>网关转发映射</th>
                    <th>运行状态</th>
                    <th>操作</th>
                  </tr>
                </thead>
                <tbody>
                  {filteredPlugins.length === 0 ? (
                    <tr>
                      <td colSpan={6} className="py-10 text-center text-xs text-slate-400">
                        尚未登记外部扩展插件，点击右上角「接入扩展插件」可按预设模板一键添加
                      </td>
                    </tr>
                  ) : (
                    filteredPlugins.map((pl) => {
                      const st = tDict('plugin_status', pl.status);
                      return (
                        <tr key={pl.plugin_id}>
                          <td className="font-medium text-slate-900">{pl.name}</td>
                          <td className="font-mono text-xs text-slate-600">{pl.plugin_id}</td>
                          <td className="font-mono text-xs text-slate-500">v{pl.version}</td>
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
        </div>
      )}

      {/* 弹窗 1：引导式租户存储隔离配置 */}
      <ModalDialog open={policyModalOpen} onClose={() => setPolicyModalOpen(false)} title="配置租户数据存储策略">
        <div className="space-y-3.5 text-xs">
          <label className="block">
            <span className="tian-required mb-1 block font-medium text-slate-700">第一步：选择目标企业 / 租户</span>
            {tenants.length > 0 ? (
              <select
                className="ant-input w-full"
                value={polTenantId}
                onChange={(e) => setPolTenantId(e.target.value)}
              >
                {tenants.map((t) => (
                  <option key={t.id} value={t.id}>
                    {t.name}（{t.code}）
                  </option>
                ))}
              </select>
            ) : (
              <input className="ant-input w-full" value={polTenantId} onChange={(e) => setPolTenantId(e.target.value)} />
            )}
          </label>

          <label className="block">
            <span className="tian-required mb-1 block font-medium text-slate-700">第二步：选择数据隔离级别</span>
            <select className="ant-input w-full" value={polMode} onChange={(e) => setPolMode(e.target.value)}>
              {isolationOptions.length > 0
                ? isolationOptions.map((o) => (
                    <option key={o.value} value={o.value}>
                      {ISOLATION_GUIDE[o.value]?.label || o.label}
                    </option>
                  ))
                : Object.entries(ISOLATION_GUIDE).map(([k, v]) => (
                    <option key={k} value={k}>
                      {v.label}
                    </option>
                  ))}
            </select>
            {ISOLATION_GUIDE[polMode] && (
              <span className="mt-1 block text-[11px] text-slate-500">{ISOLATION_GUIDE[polMode].desc}</span>
            )}
          </label>

          <div className="grid grid-cols-2 gap-3">
            <label className="block">
              <span className="mb-1 block font-medium text-slate-700">数据库分片标识</span>
              <input
                className="ant-input w-full"
                placeholder="默认 shard_01，大客户可填 shard_02"
                value={polShard}
                onChange={(e) => setPolShard(e.target.value)}
              />
            </label>
            <label className="block">
              <span className="mb-1 block font-medium text-slate-700">当前状态</span>
              <select className="ant-input w-full" value={polMigration} onChange={(e) => setPolMigration(e.target.value)}>
                {migrationOptions.map((o) => (
                  <option key={o.value} value={o.value}>
                    {o.label}
                  </option>
                ))}
              </select>
            </label>
          </div>

          {polMode === 'DEDICATED_SCHEMA' && (
            <label className="block">
              <span className="tian-required mb-1 block font-medium text-slate-700">独立 Schema 名称</span>
              <input
                className="ant-input w-full"
                placeholder="如 tenant_huaxing（仅字母数字下划线）"
                value={polSchema}
                onChange={(e) => setPolSchema(e.target.value)}
              />
            </label>
          )}

          {polMigration !== 'ACTIVE' && (
            <label className="block">
              <span className="mb-1 block font-medium text-slate-700">迁移目标分片</span>
              <input
                className="ant-input w-full"
                placeholder="如 shard_02（仅在数据迁移阶段填写）"
                value={polTargetShard}
                onChange={(e) => setPolTargetShard(e.target.value)}
              />
            </label>
          )}

          <div className="flex justify-end gap-2 border-t border-slate-100 pt-3">
            <Button onClick={() => setPolicyModalOpen(false)}>取消</Button>
            <Button variant="primary" loading={busy === 'save-pol'} onClick={handleSavePolicy}>
              保存策略
            </Button>
          </div>
        </div>
      </ModalDialog>

      {/* 弹窗 2：带快捷模板的扩展插件接入 */}
      <ModalDialog open={pluginModalOpen} onClose={() => setPluginModalOpen(false)} title="接入外部微服务插件">
        <div className="space-y-3.5 text-xs">
          <div>
            <span className="mb-1.5 block font-medium text-slate-700">快速填充常用服务模板：</span>
            <div className="flex flex-wrap gap-1.5">
              {PLUGIN_PRESETS.map((preset) => (
                <button
                  key={preset.id}
                  type="button"
                  onClick={() => {
                    setPlId(preset.id);
                    setPlName(preset.name);
                    setPlVersion(preset.version);
                    setPlPrefix(preset.prefix);
                    setPlUpstream(preset.upstream);
                    setPlPort(preset.port);
                  }}
                  className="rounded-md border border-slate-200 bg-slate-50 px-2.5 py-1 text-[11px] text-slate-700 hover:border-blue-300 hover:bg-blue-50 hover:text-[#1677ff]"
                >
                  {preset.label}
                </button>
              ))}
            </div>
          </div>

          <div className="grid grid-cols-2 gap-3">
            <label className="block">
              <span className="tian-required mb-1 block font-medium text-slate-700">插件唯一标识</span>
              <input className="ant-input w-full" value={plId} onChange={(e) => setPlId(e.target.value)} />
            </label>
            <label className="block">
              <span className="tian-required mb-1 block font-medium text-slate-700">中文显示名称</span>
              <input className="ant-input w-full" value={plName} onChange={(e) => setPlName(e.target.value)} />
            </label>
          </div>

          <div className="grid grid-cols-3 gap-3">
            <label className="block">
              <span className="mb-1 block font-medium text-slate-700">版本号</span>
              <input className="ant-input w-full" value={plVersion} onChange={(e) => setPlVersion(e.target.value)} />
            </label>
            <label className="block">
              <span className="mb-1 block font-medium text-slate-700">网关前缀</span>
              <input className="ant-input w-full" value={plPrefix} onChange={(e) => setPlPrefix(e.target.value)} />
            </label>
            <label className="block">
              <span className="mb-1 block font-medium text-slate-700">服务端口</span>
              <input className="ant-input w-full" value={plPort} onChange={(e) => setPlPort(e.target.value)} />
            </label>
          </div>

          <label className="block">
            <span className="mb-1 block font-medium text-slate-700">容器 / 内网服务名（Upstream）</span>
            <input className="ant-input w-full" value={plUpstream} onChange={(e) => setPlUpstream(e.target.value)} />
            <span className="mt-1 block text-[11px] text-slate-400">
              与 docker-compose 或 K8s 中的 Service 名称一致，网关将把前缀流量转发至此服务
            </span>
          </label>

          <div className="flex justify-end gap-2 border-t border-slate-100 pt-3">
            <Button onClick={() => setPluginModalOpen(false)}>取消</Button>
            <Button variant="primary" loading={busy === 'reg-pl'} onClick={handleRegisterPlugin}>
              确认接入
            </Button>
          </div>
        </div>
      </ModalDialog>
    </div>
  );
};
