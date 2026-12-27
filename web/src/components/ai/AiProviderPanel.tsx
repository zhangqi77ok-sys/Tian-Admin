import React, { useCallback, useEffect, useState } from 'react';
import { Layers, Pencil, Plus, Sparkles, Trash2, Zap } from 'lucide-react';
import { ModalDialog } from '../ModalDialog';
import { Button } from '../ui/Button';
import { StatusTag } from '../ui/StatusTag';
import { toast } from '../ui/Toast';
import { apiClient } from '../../lib/apiClient';

interface ProviderItem {
  id: string;
  name: string;
  provider_type: string;
  base_url: string;
  model_name: string;
  api_key_masked: string;
  has_api_key: boolean;
  context_window: number;
  is_default: boolean;
  is_enabled: boolean;
}

interface RegistrySnapshot {
  plugins: Record<string, string[]>;
}

const PROVIDER_PRESETS = [
  { label: 'DeepSeek', name: 'DeepSeek 官方', base_url: 'https://api.deepseek.com/v1', model_name: 'deepseek-chat', ctx: 64000 },
  { label: 'Gemini', name: 'Google Gemini', base_url: 'https://generativelanguage.googleapis.com/v1beta/openai', model_name: 'gemini-2.5-flash', ctx: 128000 },
  { label: '智谱 GLM', name: '智谱 GLM-4.5-Flash', base_url: 'https://open.bigmodel.cn/api/paas/v4', model_name: 'glm-4.5-flash', ctx: 128000 },
  { label: '通义千问', name: '阿里云百炼 Qwen', base_url: 'https://dashscope.aliyuncs.com/compatible-mode/v1', model_name: 'qwen-plus', ctx: 128000 },
  { label: 'Kimi', name: 'Moonshot Kimi', base_url: 'https://api.moonshot.cn/v1', model_name: 'moonshot-v1-32k', ctx: 32000 },
  { label: 'OpenAI', name: 'OpenAI GPT', base_url: 'https://api.openai.com/v1', model_name: 'gpt-4o-mini', ctx: 128000 },
  { label: 'vLLM', name: 'vLLM 服务', base_url: 'http://host.docker.internal:8000/v1', model_name: 'Qwen/Qwen3-8B', ctx: 32768 },
  { label: '本地 Ollama', name: '本地 Ollama', base_url: 'http://host.docker.internal:11434/v1', model_name: 'qwen2.5:7b', ctx: 32768 },
];

export const AiProviderPanel: React.FC = () => {
  const [providers, setProviders] = useState<ProviderItem[]>([]);
  const [registry, setRegistry] = useState<Record<string, string[]>>({});
  const [modalOpen, setModalOpen] = useState(false);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  const [name, setName] = useState('DeepSeek 官方');
  const [baseUrl, setBaseUrl] = useState('https://api.deepseek.com/v1');
  const [modelName, setModelName] = useState('deepseek-chat');
  const [apiKey, setApiKey] = useState('');
  const [contextWindow, setContextWindow] = useState('64000');
  const [isDefault, setIsDefault] = useState(true);

  const loadAll = useCallback(async () => {
    const [pRes, rRes] = await Promise.all([
      apiClient.request<ProviderItem[]>('/ai-api/api/v1/ai/providers'),
      apiClient.request<RegistrySnapshot>('/ai-api/api/v1/ai/harness/registry', { silentError: true }),
    ]);
    setProviders(pRes.data || []);
    setRegistry(rRes.data?.plugins || {});
  }, []);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const openCreateModal = () => {
    setEditingId(null);
    setName('DeepSeek 官方');
    setBaseUrl('https://api.deepseek.com/v1');
    setModelName('deepseek-chat');
    setApiKey('');
    setContextWindow('64000');
    setIsDefault(true);
    setModalOpen(true);
  };

  const openEditModal = (p: ProviderItem) => {
    setEditingId(p.id);
    setName(p.name);
    setBaseUrl(p.base_url);
    setModelName(p.model_name);
    setApiKey('');
    setContextWindow(String(p.context_window));
    setIsDefault(p.is_default);
    setModalOpen(true);
  };

  const handleSave = async () => {
    if (!name.trim() || !baseUrl.trim() || !modelName.trim()) {
      toast.error('请填写渠道名称、接口地址与模型名');
      return;
    }
    setBusy('save');
    try {
      const payload = {
        name: name.trim(),
        provider_type: 'openai_compat',
        base_url: baseUrl.trim(),
        model_name: modelName.trim(),
        api_key: apiKey.trim(),
        context_window: Number(contextWindow) || 32768,
        is_default: isDefault,
      };
      if (editingId) {
        await apiClient.request(`/ai-api/api/v1/ai/providers/${editingId}`, {
          method: 'PUT',
          body: payload,
        });
        toast.success('模型渠道已更新');
      } else {
        await apiClient.request('/ai-api/api/v1/ai/providers', {
          method: 'POST',
          body: payload,
        });
        toast.success('模型渠道已加密保存');
      }
      setApiKey('');
      setEditingId(null);
      setModalOpen(false);
      await loadAll();
    } finally {
      setBusy(null);
    }
  };

  const handleTest = async (id: string) => {
    setBusy(`test-${id}`);
    try {
      const res = await apiClient.request<{ ok: boolean; latency_ms: number; detail?: string }>(
        `/ai-api/api/v1/ai/providers/${id}/test`,
        { method: 'POST' }
      );
      if (res.data.ok) {
        toast.success(`连通成功，延迟 ${res.data.latency_ms} ms`);
      } else {
        toast.error(`连通失败：${res.data.detail || '请检查地址或密钥'}`);
      }
    } finally {
      setBusy(null);
    }
  };

  const handleDelete = async (id: string) => {
    setBusy(`del-${id}`);
    try {
      await apiClient.request(`/ai-api/api/v1/ai/providers/${id}`, { method: 'DELETE' });
      toast.success('渠道已删除');
      await loadAll();
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="space-y-4">
      <div className="ant-card overflow-hidden">
        <div className="flex items-center justify-between border-b border-slate-100 px-4 py-3">
          <div>
            <div className="text-[13px] font-semibold text-slate-900">模型渠道配置（OpenAI 兼容线协议）</div>
            <div className="text-[11px] text-slate-400">API Key 采用 AES-256-GCM 加密落盘，页面与日志仅展示脱敏掩码</div>
          </div>
          <Button variant="primary" size="sm" icon={<Plus className="h-3.5 w-3.5" />} onClick={openCreateModal}>
            添加渠道
          </Button>
        </div>
        <div className="table-wrapper">
          <table className="tian-table">
            <thead>
              <tr>
                <th>渠道名称</th>
                <th>模型名</th>
                <th>接口地址</th>
                <th>密钥状态</th>
                <th>上下文窗口</th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              {providers.length === 0 ? (
                <tr>
                  <td colSpan={6} className="py-10 text-center text-xs text-slate-400">
                    尚未配置模型渠道，点击右上角「添加渠道」可一键填充 DeepSeek / 通义千问 / Ollama
                  </td>
                </tr>
              ) : (
                providers.map((p) => (
                  <tr key={p.id}>
                    <td className="font-medium text-slate-900">
                      {p.name}
                      {p.is_default && (
                        <StatusTag tone="blue" dot className="ml-2">
                          默认
                        </StatusTag>
                      )}
                    </td>
                    <td className="font-mono text-xs">{p.model_name}</td>
                    <td className="font-mono text-xs text-slate-500">{p.base_url}</td>
                    <td className="font-mono text-xs">
                      {p.has_api_key ? (
                        <StatusTag tone="green">{p.api_key_masked || '已加密'}</StatusTag>
                      ) : (
                        <StatusTag tone="default">免密（本地）</StatusTag>
                      )}
                    </td>
                    <td className="font-mono text-xs text-slate-500">{p.context_window}</td>
                    <td>
                      <div className="flex gap-1.5">
                        <Button
                          size="sm"
                          icon={<Zap className="h-3 w-3" />}
                          loading={busy === `test-${p.id}`}
                          onClick={() => void handleTest(p.id)}
                        >
                          测通
                        </Button>
                        <Button
                          size="sm"
                          icon={<Pencil className="h-3 w-3" />}
                          onClick={() => openEditModal(p)}
                        >
                          编辑
                        </Button>
                        <Button
                          size="sm"
                          variant="danger"
                          icon={<Trash2 className="h-3 w-3" />}
                          loading={busy === `del-${p.id}`}
                          onClick={() => void handleDelete(p.id)}
                        >
                          删除
                        </Button>
                      </div>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>

      {/* Harness 已加载插件自省 */}
      <div className="ant-card p-4">
        <div className="mb-3 flex items-center gap-2 text-[13px] font-semibold text-slate-900">
          <Layers className="h-4 w-4 text-[#1677ff]" />
          已挂载的 Agent Harness 底座插件
        </div>
        <div className="grid grid-cols-1 gap-3 text-xs md:grid-cols-3">
          {Object.entries(registry).map(([group, items]) => (
            <div key={group} className="rounded-md border border-slate-200 bg-slate-50/50 p-3">
              <div className="mb-1.5 font-mono text-[11px] font-semibold uppercase text-slate-500">{group}</div>
              <div className="flex flex-wrap gap-1.5">
                {items.length === 0 ? (
                  <span className="text-[11px] text-slate-400">待插拔</span>
                ) : (
                  items.map((item) => (
                    <StatusTag key={item} tone="blue">
                      {item}
                    </StatusTag>
                  ))
                )}
              </div>
            </div>
          ))}
        </div>
      </div>

      <ModalDialog open={modalOpen} onClose={() => setModalOpen(false)} title={editingId ? '编辑大模型渠道' : '添加大模型渠道'}>
        <div className="space-y-3 text-xs">
          <div>
            <div className="mb-1.5 flex items-center gap-1 font-medium text-slate-700">
              <Sparkles className="h-3.5 w-3.5 text-[#1677ff]" />
              快捷填充常用厂商：
            </div>
            <div className="flex flex-wrap gap-1.5">
              {PROVIDER_PRESETS.map((preset) => (
                <button
                  key={preset.label}
                  type="button"
                  onClick={() => {
                    setName(preset.name);
                    setBaseUrl(preset.base_url);
                    setModelName(preset.model_name);
                    setContextWindow(String(preset.ctx));
                  }}
                  className="rounded border border-slate-200 bg-slate-50 px-2.5 py-1 text-[11px] hover:border-blue-300 hover:bg-blue-50 hover:text-[#1677ff]"
                >
                  {preset.label}
                </button>
              ))}
            </div>
          </div>

          <label className="block">
            <span className="tian-required mb-1 block font-medium text-slate-700">渠道名称</span>
            <input className="ant-input w-full" value={name} onChange={(e) => setName(e.target.value)} />
          </label>
          <label className="block">
            <span className="tian-required mb-1 block font-medium text-slate-700">Base URL（OpenAI 兼容）</span>
            <input className="ant-input w-full font-mono" value={baseUrl} onChange={(e) => setBaseUrl(e.target.value)} />
          </label>
          <div className="grid grid-cols-2 gap-3">
            <label className="block">
              <span className="tian-required mb-1 block font-medium text-slate-700">模型名称</span>
              <input className="ant-input w-full font-mono" value={modelName} onChange={(e) => setModelName(e.target.value)} />
            </label>
            <label className="block">
              <span className="mb-1 block font-medium text-slate-700">上下文窗口（Tokens）</span>
              <input className="ant-input w-full font-mono" value={contextWindow} onChange={(e) => setContextWindow(e.target.value)} />
            </label>
          </div>
          <label className="block">
            <span className="mb-1 block font-medium text-slate-700">
              {editingId ? 'API Key（留空则保留原密钥）' : 'API Key（本地 Ollama 可留空）'}
            </span>
            <input
              type="password"
              className="ant-input w-full font-mono"
              placeholder={editingId ? '留空不修改' : 'sk-...'}
              value={apiKey}
              onChange={(e) => setApiKey(e.target.value)}
            />
          </label>
          <label className="inline-flex cursor-pointer items-center gap-2 text-slate-700">
            <input type="checkbox" checked={isDefault} onChange={(e) => setIsDefault(e.target.checked)} />
            设为当前租户默认模型渠道
          </label>

          <div className="flex justify-end gap-2 border-t border-slate-100 pt-3">
            <Button onClick={() => setModalOpen(false)}>取消</Button>
            <Button variant="primary" loading={busy === 'save'} onClick={() => void handleSave()}>
              {editingId ? '保存修改' : '加密保存'}
            </Button>
          </div>
        </div>
      </ModalDialog>
    </div>
  );
};
