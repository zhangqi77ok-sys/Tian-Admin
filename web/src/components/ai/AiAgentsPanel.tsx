import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  ArrowLeft,
  Bot,
  Download,
  Play,
  Plus,
  Rocket,
  Save,
  Search,
  Trash2,
  Upload,
  Wrench,
} from 'lucide-react';
import { AiChartBlock, type ChartSpec } from './AiChartBlock';
import { MarkdownView } from './MarkdownView';
import { Button } from '../ui/Button';
import { StatusTag } from '../ui/StatusTag';
import { toast } from '../ui/Toast';
import { apiClient } from '../../lib/apiClient';

export interface ExpertAgentItem {
  id: string;
  version: string;
  name: string;
  avatar: string;
  role: string;
  system_prompt: string;
  allowed_tools: string[];
  knowledge_categories: string[];
  ontology_entities: string[];
  model_provider_id: string;
  fallback_provider_ids: string[];
  temperature: number;
  memory_turns: number;
  max_steps: number;
  token_budget: number;
  category: string;
  status: 'DRAFT' | 'PUBLISHED' | string;
  enabled: boolean;
  scope: string;
  opener: string;
  welcome_message?: string;
  starters: string[];
  skills: Array<{ name: string; content: string }>;
}

interface ToolOption {
  name: string;
  description: string;
  risk_level: string;
}

interface ProviderOption {
  id: string;
  name: string;
  model_name: string;
}

interface PreviewMsg {
  role: 'user' | 'assistant';
  text: string;
  meta?: string;
  charts?: ChartSpec[];
}

const CATEGORY_TONES: Record<string, 'blue' | 'green' | 'purple' | 'orange' | 'default'> = {
  IOT: 'blue',
  DATA: 'purple',
  RAG: 'green',
  LOWCODE: 'orange',
  AUDIT: 'default',
  GENERAL: 'default',
};

const CAT_FILTERS = ['ALL', 'IOT', 'DATA', 'RAG', 'LOWCODE', 'AUDIT', 'GENERAL'];

export const AiAgentsPanel: React.FC = () => {
  const [agents, setAgents] = useState<ExpertAgentItem[]>([]);
  const [tools, setTools] = useState<ToolOption[]>([]);
  const [providers, setProviders] = useState<ProviderOption[]>([]);
  const [ontologyNames, setOntologyNames] = useState<string[]>([]);
  const [filterCat, setFilterCat] = useState('ALL');
  const [searchKw, setSearchKw] = useState('');
  const [busy, setBusy] = useState<string | null>(null);
  const zipInputRef = useRef<HTMLInputElement | null>(null);

  // Studio 双栏编辑态（null 表示停留在“专家广场列表”）
  const [studioDraft, setStudioDraft] = useState<ExpertAgentItem | null>(null);
  const [isNewDraft, setIsNewDraft] = useState(false);
  const [startersText, setStartersText] = useState('');

  // Studio 右侧 Playground 实时调试
  const [previewMsgs, setPreviewMsgs] = useState<PreviewMsg[]>([]);
  const [previewInput, setPreviewInput] = useState('');
  const [previewLoading, setPreviewLoading] = useState(false);

  const loadAll = useCallback(async () => {
    const [aRes, rRes, pRes, oRes] = await Promise.all([
      apiClient.request<ExpertAgentItem[]>('/ai-api/api/v1/ai/agents'),
      apiClient.request<{ tools: ToolOption[] }>('/ai-api/api/v1/ai/harness/registry', { silentError: true }),
      apiClient.request<ProviderOption[]>('/ai-api/api/v1/ai/providers', { silentError: true }),
      apiClient.request<{ entities: Array<{ name: string }> }>('/ai-api/api/v1/ai/ontology', { silentError: true }),
    ]);
    setAgents(aRes.data || []);
    setTools((rRes.data?.tools || []).filter((t) => t.name !== 'agent.delegate'));
    setProviders(pRes.data || []);
    setOntologyNames((oRes.data?.entities || []).map((e) => e.name));
  }, []);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const openStudio = (agent: ExpertAgentItem, isNew = false) => {
    setStudioDraft({
      ...agent,
      allowed_tools: [...(agent.allowed_tools || [])],
      knowledge_categories: [...(agent.knowledge_categories || [])],
      ontology_entities: [...(agent.ontology_entities || [])],
      fallback_provider_ids: [...(agent.fallback_provider_ids || [])],
      starters: [...(agent.starters || [])],
      skills: [...(agent.skills || [])],
    });
    setStartersText((agent.starters || []).join('，'));
    setIsNewDraft(isNew);
    setPreviewMsgs([]);
    setPreviewInput('');
  };

  const handleCreateNew = () => {
    openStudio(
      {
        id: `expert-${Math.floor(Math.random() * 900 + 100)}`,
        version: '1.0.0',
        name: '未命名业务专家',
        avatar: '专',
        role: '专职处理某类业务查询与分析任务',
        system_prompt:
          '你是 {{tenant_name}} 的专职业务专家（今日 {{current_date}}）。请准确、简洁作答，多条记录请用 Markdown 表格呈现。',
        allowed_tools: [],
        knowledge_categories: [],
        ontology_entities: [],
        model_provider_id: '',
        fallback_provider_ids: [],
        temperature: 0.2,
        memory_turns: 10,
        max_steps: 4,
        token_budget: 8000,
        category: 'GENERAL',
        status: 'DRAFT',
        enabled: false,
        scope: 'TENANT_ALL',
        opener: '你好！请直接告诉我需要处理的业务问题。',
        starters: ['查看当前最新业务概况'],
        skills: [],
      },
      true
    );
  };

  const handleUploadZip = async (file: File | null) => {
    if (!file) return;
    setBusy('upload');
    try {
      const form = new FormData();
      form.append('file', file);
      const ctx = apiClient.getContext();
      const headers: Record<string, string> = {};
      if (ctx.accessToken) headers.Authorization = `Bearer ${ctx.accessToken}`;
      if (ctx.tenantId) headers['X-Tenant-Id'] = ctx.tenantId;
      const resp = await window.fetch('/ai-api/api/v1/ai/agents/upload-package', {
        method: 'POST',
        headers,
        body: form,
      });
      const data = await resp.json();
      if (!resp.ok) {
        toast.error(data?.detail || '专家包上传校验失败');
        return;
      }
      toast.success(
        `专家包已导入为草稿（工具 +${(data.registered_tools || []).length}，Skill +${data.imported_skills || 0}，评测用例 +${data.imported_eval_cases || 0}）`
      );
      await loadAll();
      if (data.agent) {
        openStudio(data.agent as ExpertAgentItem, false);
      }
    } finally {
      setBusy(null);
      if (zipInputRef.current) zipInputRef.current.value = '';
    }
  };

  const handleExportZip = async (agentId: string, version: string) => {
    const ctx = apiClient.getContext();
    const headers: Record<string, string> = {};
    if (ctx.accessToken) headers.Authorization = `Bearer ${ctx.accessToken}`;
    if (ctx.tenantId) headers['X-Tenant-Id'] = ctx.tenantId;
    const resp = await window.fetch(`/ai-api/api/v1/ai/agents/${agentId}/export-package`, { headers });
    if (!resp.ok) {
      toast.error('导出专家包失败');
      return;
    }
    const blob = await resp.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `${agentId}-v${version || '1.0.0'}.zip`;
    a.click();
    URL.revokeObjectURL(url);
    toast.success(`已导出 ${agentId}-v${version || '1.0.0'}.zip`);
  };

  const handleSaveStudio = async (publish: boolean) => {
    if (!studioDraft) return;
    if (!studioDraft.id.trim() || !studioDraft.name.trim() || !studioDraft.role.trim() || !studioDraft.system_prompt.trim()) {
      toast.error('请填写专家 ID、名称、职责与专职指令');
      return;
    }
    setBusy(publish ? 'publish' : 'save');
    try {
      const nextStatus = publish ? 'PUBLISHED' : studioDraft.status === 'PUBLISHED' ? 'DRAFT' : 'DRAFT';
      const parsedStarters = startersText
        .split(/[,，\n]+/)
        .map((s) => s.trim())
        .filter(Boolean);
      const payload = {
        ...studioDraft,
        status: nextStatus,
        enabled: nextStatus === 'PUBLISHED',
        starters: parsedStarters,
        welcome_message: studioDraft.opener,
      };
      const res = isNewDraft
        ? await apiClient.request<ExpertAgentItem>('/ai-api/api/v1/ai/agents', { method: 'POST', body: payload })
        : await apiClient.request<ExpertAgentItem>(`/ai-api/api/v1/ai/agents/${studioDraft.id}`, {
            method: 'PUT',
            body: payload,
          });
      setIsNewDraft(false);
      setStudioDraft(res.data);
      toast.success(publish ? '专家已发布上线，对话与主 Agent 自动发现立即可用' : '草稿已保存');
      await loadAll();
    } finally {
      setBusy(null);
    }
  };

  const handleTogglePublish = async (agent: ExpertAgentItem) => {
    setBusy(`toggle-${agent.id}`);
    try {
      const ep = agent.enabled ? 'unpublish' : 'publish';
      await apiClient.request(`/ai-api/api/v1/ai/agents/${agent.id}/${ep}`, { method: 'POST' });
      toast.success(agent.enabled ? '已下架为草稿' : '已发布上线');
      await loadAll();
    } finally {
      setBusy(null);
    }
  };

  const handleDelete = async (agentId: string) => {
    setBusy(`del-${agentId}`);
    try {
      await apiClient.request(`/ai-api/api/v1/ai/agents/${agentId}`, { method: 'DELETE' });
      toast.success('专家 Agent 已卸载删除');
      if (studioDraft?.id === agentId) setStudioDraft(null);
      await loadAll();
    } finally {
      setBusy(null);
    }
  };

  const handleSendPreview = async (overrideText?: string) => {
    if (!studioDraft) return;
    if (isNewDraft) {
      toast.error('请先点击「保存草稿」后再在右侧 Playground 调试');
      return;
    }
    const text = (overrideText ?? previewInput).trim();
    if (!text || previewLoading) return;
    setPreviewInput('');
    setPreviewMsgs((prev) => [...prev, { role: 'user', text }]);
    setPreviewLoading(true);
    try {
      const res = await apiClient.request<{
        model_name: string;
        answer: string;
        tools_called: string[];
        charts: ChartSpec[];
        total_tokens: number;
        latency_ms: number;
        error?: string;
      }>(`/ai-api/api/v1/ai/agents/${studioDraft.id}/preview-chat`, {
        method: 'POST',
        body: {
          message: text,
          provider_id: studioDraft.model_provider_id || null,
          enable_thinking: false,
          system_prompt: studioDraft.system_prompt,
          role: studioDraft.role,
          allowed_tools: studioDraft.allowed_tools,
          max_steps: studioDraft.max_steps,
          token_budget: studioDraft.token_budget,
          skills: studioDraft.skills,
        },
      });
      const d = res.data;
      setPreviewMsgs((prev) => [
        ...prev,
        {
          role: 'assistant',
          text: d.error ? `⚠️ ${d.error}` : d.answer || '（无文本返回）',
          meta: `${d.model_name} · ${Math.round(d.latency_ms)}ms · ${d.total_tokens} tok · 工具[${d.tools_called.join(', ') || '无'}]`,
          charts: d.charts,
        },
      ]);
    } finally {
      setPreviewLoading(false);
    }
  };

  // ==================== 视图 2：左右双栏 Studio 编排工作台 ====================
  if (studioDraft) {
    const toggleListField = (
      field: 'allowed_tools' | 'ontology_entities' | 'fallback_provider_ids',
      val: string
    ) => {
      setStudioDraft((prev) => {
        if (!prev) return prev;
        const arr = prev[field] || [];
        return {
          ...prev,
          [field]: arr.includes(val) ? arr.filter((x) => x !== val) : [...arr, val],
        };
      });
    };

    return (
      <div className="space-y-3">
        {/* Studio 顶部操作栏 */}
        <div className="ant-card flex flex-wrap items-center justify-between gap-3 px-4 py-2.5">
          <div className="flex items-center gap-2.5">
            <Button size="sm" icon={<ArrowLeft className="h-3.5 w-3.5" />} onClick={() => setStudioDraft(null)}>
              返回专家广场
            </Button>
            <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-[#1677ff] text-xs font-bold text-white">
              {studioDraft.avatar || studioDraft.name.slice(0, 2)}
            </div>
            <div>
              <div className="flex items-center gap-2 text-sm font-semibold text-slate-900">
                {studioDraft.name || '未命名专家'}
                <StatusTag tone={studioDraft.status === 'PUBLISHED' ? 'green' : 'orange'} dot>
                  {studioDraft.status === 'PUBLISHED' ? '已发布' : '草稿'}
                </StatusTag>
                <span className="font-mono text-[11px] font-normal text-slate-400">v{studioDraft.version}</span>
              </div>
              <div className="font-mono text-[11px] text-slate-400">{studioDraft.id}</div>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {!isNewDraft && (
              <Button
                size="sm"
                icon={<Download className="h-3.5 w-3.5" />}
                onClick={() => void handleExportZip(studioDraft.id, studioDraft.version)}
              >
                导出 .zip 包
              </Button>
            )}
            <Button
              size="sm"
              icon={<Save className="h-3.5 w-3.5" />}
              loading={busy === 'save'}
              onClick={() => void handleSaveStudio(false)}
            >
              保存草稿
            </Button>
            <Button
              size="sm"
              variant="primary"
              icon={<Rocket className="h-3.5 w-3.5" />}
              loading={busy === 'publish'}
              onClick={() => void handleSaveStudio(true)}
            >
              发布上线
            </Button>
          </div>
        </div>

        {/* 左右双栏：左 7 列配置编排 + 右 5 列实时调试 */}
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
          <div className="space-y-3 lg:col-span-7 text-xs">
            <div className="ant-card p-4 space-y-3">
              <div className="font-semibold text-slate-900">一、身份信息与可见权限</div>
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                <label className="block">
                  <span className="tian-required mb-1 block text-slate-600">专家 ID</span>
                  <input
                    className="ant-input w-full font-mono"
                    disabled={!isNewDraft}
                    value={studioDraft.id}
                    onChange={(e) => setStudioDraft({ ...studioDraft, id: e.target.value })}
                  />
                </label>
                <label className="block">
                  <span className="tian-required mb-1 block text-slate-600">专家名称</span>
                  <input
                    className="ant-input w-full"
                    value={studioDraft.name}
                    onChange={(e) => setStudioDraft({ ...studioDraft, name: e.target.value })}
                  />
                </label>
                <label className="block">
                  <span className="mb-1 block text-slate-600">版本 / 头像简称</span>
                  <div className="flex gap-1.5">
                    <input
                      className="ant-input w-2/3 font-mono"
                      value={studioDraft.version}
                      onChange={(e) => setStudioDraft({ ...studioDraft, version: e.target.value })}
                    />
                    <input
                      className="ant-input w-1/3 text-center"
                      maxLength={4}
                      value={studioDraft.avatar}
                      onChange={(e) => setStudioDraft({ ...studioDraft, avatar: e.target.value })}
                    />
                  </div>
                </label>
              </div>

              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <label className="block">
                  <span className="mb-1 block text-slate-600">业务分类</span>
                  <select
                    className="ant-input w-full"
                    value={studioDraft.category}
                    onChange={(e) => setStudioDraft({ ...studioDraft, category: e.target.value })}
                  >
                    <option value="IOT">IOT 运维</option>
                    <option value="DATA">DATA 问数 (NL2DSL)</option>
                    <option value="RAG">RAG 知识库</option>
                    <option value="LOWCODE">LOWCODE 表单流程</option>
                    <option value="AUDIT">AUDIT 复核审计</option>
                    <option value="GENERAL">GENERAL 通用</option>
                  </select>
                </label>
                <label className="block">
                  <span className="mb-1 block text-slate-600">可见范围（RBAC）</span>
                  <select
                    className="ant-input w-full"
                    value={studioDraft.scope}
                    onChange={(e) => setStudioDraft({ ...studioDraft, scope: e.target.value })}
                  >
                    <option value="TENANT_ALL">全租户可见</option>
                    <option value="OPS_ROLE">仅运维角色可见</option>
                    <option value="ADMIN_ONLY">仅管理员可见</option>
                  </select>
                </label>
              </div>

              <label className="block">
                <span className="tian-required mb-1 block text-slate-600">
                  一句话职责简介（用于主 Agent L1 自动发现与专家广场展示）
                </span>
                <input
                  className="ant-input w-full"
                  value={studioDraft.role}
                  onChange={(e) => setStudioDraft({ ...studioDraft, role: e.target.value })}
                />
              </label>
            </div>

            <div className="ant-card p-4 space-y-2.5">
              <div className="flex items-center justify-between">
                <span className="font-semibold text-slate-900">二、人设与专职指令（prompt.md）</span>
                <span className="font-mono text-[10px] text-slate-400">
                  {'支持 {{tenant_name}} {{user_id}} {{current_date}}'}
                </span>
              </div>
              <textarea
                rows={5}
                className="ant-input w-full font-mono text-xs leading-relaxed"
                value={studioDraft.system_prompt}
                onChange={(e) => setStudioDraft({ ...studioDraft, system_prompt: e.target.value })}
              />
            </div>

            <div className="ant-card p-4 space-y-3">
              <div className="font-semibold text-slate-900">三、专属模型、降级链与推理预算</div>
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                <label className="block">
                  <span className="mb-1 block text-slate-600">主模型渠道</span>
                  <select
                    className="ant-input w-full"
                    value={studioDraft.model_provider_id}
                    onChange={(e) => setStudioDraft({ ...studioDraft, model_provider_id: e.target.value })}
                  >
                    <option value="">跟随租户默认渠道</option>
                    {providers.map((p) => (
                      <option key={p.id} value={p.id}>
                        {p.name}
                      </option>
                    ))}
                  </select>
                </label>
                <label className="block">
                  <span className="mb-1 block text-slate-600">记忆轮数 / 最大步数</span>
                  <div className="flex gap-1.5">
                    <input
                      type="number"
                      min={2}
                      max={40}
                      className="ant-input w-1/2 font-mono"
                      value={studioDraft.memory_turns}
                      onChange={(e) => setStudioDraft({ ...studioDraft, memory_turns: Number(e.target.value) || 10 })}
                    />
                    <input
                      type="number"
                      min={1}
                      max={8}
                      className="ant-input w-1/2 font-mono"
                      value={studioDraft.max_steps}
                      onChange={(e) => setStudioDraft({ ...studioDraft, max_steps: Number(e.target.value) || 4 })}
                    />
                  </div>
                </label>
                <label className="block">
                  <span className="mb-1 block text-slate-600">单轮 Token 预算</span>
                  <input
                    type="number"
                    min={500}
                    max={20000}
                    step={500}
                    className="ant-input w-full font-mono"
                    value={studioDraft.token_budget}
                    onChange={(e) => setStudioDraft({ ...studioDraft, token_budget: Number(e.target.value) || 8000 })}
                  />
                </label>
              </div>
              {providers.length > 1 && (
                <div>
                  <span className="mb-1 block text-[11px] text-slate-500">
                    备用降级模型链（主模型 5xx/超时时自动无感切换）：
                  </span>
                  <div className="flex flex-wrap gap-1.5">
                    {providers.map((p) => {
                      const on = studioDraft.fallback_provider_ids.includes(p.id);
                      return (
                        <button
                          key={p.id}
                          type="button"
                          onClick={() => toggleListField('fallback_provider_ids', p.id)}
                          className={`rounded border px-2 py-1 text-[11px] ${
                            on
                              ? 'border-emerald-500 bg-emerald-50 font-medium text-emerald-700'
                              : 'border-slate-200 bg-white text-slate-600'
                          }`}
                        >
                          {on ? '✓ ' : '+ '}
                          {p.name}
                        </button>
                      );
                    })}
                  </div>
                </div>
              )}
            </div>

            <div className="ant-card p-4 space-y-3">
              <div className="flex items-center justify-between">
                <span className="font-semibold text-slate-900">四、能力挂载（工具白名单 · 数据本体）</span>
                <span className="text-[11px] text-slate-400">运行时严格与用户 IAM 权限取 OBO 交集</span>
              </div>
              <div className="flex flex-wrap gap-1.5 rounded-md border border-slate-200 bg-slate-50 p-2">
                {tools.map((t) => {
                  const on = studioDraft.allowed_tools.includes(t.name);
                  return (
                    <button
                      key={t.name}
                      type="button"
                      title={t.description}
                      onClick={() => toggleListField('allowed_tools', t.name)}
                      className={`rounded border px-2 py-1 font-mono text-[11px] ${
                        on
                          ? 'border-[#1677ff] bg-blue-50 font-medium text-[#1677ff]'
                          : 'border-slate-200 bg-white text-slate-600'
                      }`}
                    >
                      {on ? '✓ ' : '+ '}
                      {t.name}
                    </button>
                  );
                })}
              </div>
              {ontologyNames.length > 0 && (
                <div>
                  <span className="mb-1 block text-[11px] text-slate-500">挂载 NL2DSL 数据本体：</span>
                  <div className="flex flex-wrap gap-1.5">
                    {ontologyNames.map((oname) => {
                      const on = studioDraft.ontology_entities.includes(oname);
                      return (
                        <button
                          key={oname}
                          type="button"
                          onClick={() => toggleListField('ontology_entities', oname)}
                          className={`rounded border px-2 py-0.5 font-mono text-[11px] ${
                            on
                              ? 'border-purple-500 bg-purple-50 text-purple-700'
                              : 'border-slate-200 bg-white text-slate-600'
                          }`}
                        >
                          {on ? '✓ ' : '+ '}
                          {oname}
                        </button>
                      );
                    })}
                  </div>
                </div>
              )}
            </div>

            <div className="ant-card p-4 space-y-2.5">
              <div className="font-semibold text-slate-900">五、对话体验（开场白与推荐提问）</div>
              <label className="block">
                <span className="mb-1 block text-slate-600">开场白（Opener）</span>
                <input
                  className="ant-input w-full"
                  value={studioDraft.opener}
                  onChange={(e) => setStudioDraft({ ...studioDraft, opener: e.target.value })}
                />
              </label>
              <label className="block">
                <span className="mb-1 block text-slate-600">引导问题（逗号分隔）</span>
                <input
                  className="ant-input w-full"
                  value={startersText}
                  onChange={(e) => setStartersText(e.target.value)}
                />
              </label>
            </div>
          </div>

          {/* 右栏：实时调试预览 Playground */}
          <div className="lg:col-span-5">
            <div className="ant-card sticky top-4 flex flex-col p-4 space-y-3 text-xs">
              <div className="flex items-center justify-between border-b border-slate-100 pb-2.5">
                <div>
                  <div className="font-semibold text-slate-900">实时调试预览（Playground）</div>
                  <div className="text-[11px] text-slate-400">
                    左侧改动即时传入本调试窗口，验证通过后再发布上线
                  </div>
                </div>
                <Button size="sm" onClick={() => setPreviewMsgs([])}>
                  清空
                </Button>
              </div>

              <div className="max-h-[420px] min-h-[260px] space-y-2.5 overflow-y-auto pr-1">
                {previewMsgs.length === 0 ? (
                  <div className="rounded-lg border border-dashed border-slate-200 bg-slate-50/70 p-3 text-slate-500">
                    <div className="mb-1 font-medium text-slate-700">开场白预览：</div>
                    <div>{studioDraft.opener || '（未设置开场白）'}</div>
                  </div>
                ) : (
                  previewMsgs.map((m, idx) =>
                    m.role === 'user' ? (
                      <div key={idx} className="flex justify-end">
                        <div className="max-w-[85%] rounded-lg bg-[#1677ff] px-3 py-1.5 text-white">{m.text}</div>
                      </div>
                    ) : (
                      <div key={idx} className="rounded-lg border border-slate-200 bg-white p-2.5 space-y-2">
                        {m.meta && <div className="font-mono text-[10px] text-slate-400">{m.meta}</div>}
                        {m.charts && m.charts.length > 0 && (
                          <div className="space-y-2">
                            {m.charts.map((sp, ci) => (
                              <AiChartBlock key={ci} spec={sp} />
                            ))}
                          </div>
                        )}
                        <MarkdownView content={m.text} />
                      </div>
                    )
                  )
                )}
              </div>

              {startersText.trim() && (
                <div className="flex flex-wrap gap-1.5 border-t border-slate-100 pt-2">
                  {startersText
                    .split(/[,，\n]+/)
                    .map((s) => s.trim())
                    .filter(Boolean)
                    .slice(0, 4)
                    .map((st, idx) => (
                      <button
                        key={idx}
                        type="button"
                        onClick={() => void handleSendPreview(st)}
                        className="rounded-full border border-slate-200 bg-slate-50 px-2.5 py-0.5 text-[11px] text-slate-600 hover:border-[#1677ff] hover:text-[#1677ff]"
                      >
                        {st}
                      </button>
                    ))}
                </div>
              )}

              <div className="flex gap-2">
                <input
                  className="ant-input flex-1 text-xs"
                  placeholder="输入测试问题实时调试…"
                  value={previewInput}
                  onChange={(e) => setPreviewInput(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter') void handleSendPreview();
                  }}
                />
                <Button
                  size="sm"
                  variant="primary"
                  icon={<Play className="h-3 w-3" />}
                  loading={previewLoading}
                  onClick={() => void handleSendPreview()}
                >
                  测试
                </Button>
              </div>
            </div>
          </div>
        </div>
      </div>
    );
  }

  // ==================== 视图 1：专家广场管理列表 ====================
  const filtered = agents.filter((a) => {
    if (filterCat !== 'ALL' && a.category !== filterCat) return false;
    const kw = searchKw.trim().toLowerCase();
    if (kw && !(a.name.toLowerCase().includes(kw) || a.role.toLowerCase().includes(kw) || a.id.toLowerCase().includes(kw))) {
      return false;
    }
    return true;
  });

  return (
    <div className="space-y-4">
      <input
        ref={zipInputRef}
        type="file"
        accept=".zip"
        className="hidden"
        onChange={(e) => void handleUploadZip(e.target.files?.[0] || null)}
      />

      <div className="ant-card flex flex-wrap items-center justify-between gap-3 px-4 py-3">
        <div>
          <div className="text-[13px] font-semibold text-slate-900">
            专家 Agent 热插拔广场（共 {agents.length} 位，已发布 {agents.filter((a) => a.enabled).length} 位）
          </div>
          <div className="text-[11px] text-slate-500">
            支持上传声明式 <code className="font-mono">.zip</code> 专家包免重启热加载；已发布专家自动纳入主 Agent 发现目录（支持自动下发、用户选专家与 <code className="font-mono">@专家</code> 唤起）
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Button
            size="sm"
            icon={<Upload className="h-3.5 w-3.5" />}
            loading={busy === 'upload'}
            onClick={() => zipInputRef.current?.click()}
          >
            上传专家包 (.zip)
          </Button>
          <Button variant="primary" size="sm" icon={<Plus className="h-3.5 w-3.5" />} onClick={handleCreateNew}>
            在线创建专家
          </Button>
        </div>
      </div>

      {/* 分类筛选 + 搜索 */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap gap-1.5">
          {CAT_FILTERS.map((cat) => (
            <button
              key={cat}
              type="button"
              onClick={() => setFilterCat(cat)}
              className={`rounded-md border px-2.5 py-1 text-xs transition ${
                filterCat === cat
                  ? 'border-[#1677ff] bg-[#1677ff] font-medium text-white'
                  : 'border-slate-200 bg-white text-slate-600 hover:bg-slate-50'
              }`}
            >
              {cat === 'ALL' ? '全部' : cat}
            </button>
          ))}
        </div>
        <div className="relative">
          <Search className="pointer-events-none absolute top-1/2 left-2.5 h-3.5 w-3.5 -translate-y-1/2 text-slate-400" />
          <input
            className="ant-input h-8 w-56 pl-8 text-xs"
            placeholder="搜索专家名称、ID 或职责…"
            value={searchKw}
            onChange={(e) => setSearchKw(e.target.value)}
          />
        </div>
      </div>

      {/* 专家卡片网格 */}
      <div className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-3">
        {filtered.map((a) => (
          <div
            key={a.id}
            className={`ant-card flex flex-col justify-between p-4 transition ${
              a.enabled ? 'border-slate-200' : 'border-dashed border-slate-300 bg-slate-50/70'
            }`}
          >
            <div>
              <div className="flex items-start justify-between gap-2">
                <div className="flex items-center gap-2.5">
                  <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-blue-50 text-xs font-bold text-[#1677ff]">
                    {a.avatar || <Bot className="h-4 w-4" />}
                  </div>
                  <div>
                    <div className="flex items-center gap-1.5 text-[13px] font-semibold text-slate-900">
                      {a.name}
                      <StatusTag tone={CATEGORY_TONES[a.category] || 'default'}>{a.category || 'GENERAL'}</StatusTag>
                    </div>
                    <div className="font-mono text-[10px] text-slate-400">
                      {a.id} · v{a.version || '1.0.0'}
                    </div>
                  </div>
                </div>
                <StatusTag tone={a.enabled ? 'green' : 'orange'} dot>
                  {a.enabled ? '已发布' : '草稿'}
                </StatusTag>
              </div>

              <p className="mt-2.5 line-clamp-2 text-xs leading-relaxed text-slate-600">{a.role}</p>

              <div className="mt-2.5 flex flex-wrap items-center gap-1">
                <Wrench className="h-3 w-3 text-slate-400" />
                {a.allowed_tools.length === 0 ? (
                  <span className="text-[10px] text-slate-400">知识库 / 纯推理</span>
                ) : (
                  a.allowed_tools.map((tn) => (
                    <span
                      key={tn}
                      className="rounded bg-blue-50/80 px-1.5 py-0.5 font-mono text-[10px] text-[#1677ff]"
                    >
                      {tn}
                    </span>
                  ))
                )}
              </div>
            </div>

            <div className="mt-3 flex items-center justify-between border-t border-slate-100 pt-2.5 text-[11px]">
              <span className="font-mono text-[10px] text-slate-400">
                ≤{a.max_steps} 步 · {a.token_budget} tok
              </span>
              <div className="flex items-center gap-1.5">
                <Button size="sm" onClick={() => void handleExportZip(a.id, a.version)} title="导出为 .zip 专家包">
                  <Download className="h-3 w-3" />
                </Button>
                <Button
                  size="sm"
                  loading={busy === `toggle-${a.id}`}
                  onClick={() => void handleTogglePublish(a)}
                >
                  {a.enabled ? '下架' : '发布'}
                </Button>
                <Button size="sm" variant="primary" onClick={() => openStudio(a, false)}>
                  编排调试
                </Button>
                <Button
                  size="sm"
                  variant="danger"
                  loading={busy === `del-${a.id}`}
                  onClick={() => void handleDelete(a.id)}
                >
                  <Trash2 className="h-3 w-3" />
                </Button>
              </div>
            </div>
          </div>
        ))}
      </div>
    </div>
  );
};
