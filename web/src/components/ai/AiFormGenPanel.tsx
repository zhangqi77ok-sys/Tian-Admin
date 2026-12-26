import React, { useState } from 'react';
import { Check, Copy, Save } from 'lucide-react';
import { Button } from '../ui/Button';
import { toast } from '../ui/Toast';
import { useApp } from '../../context/AppContext';
import { apiClient } from '../../lib/apiClient';

export const AiFormGenPanel: React.FC = () => {
  const { session } = useApp();
  const tenantId = session?.effective_tenant_id || '';

  const [prompt, setPrompt] = useState('');
  const [formKey, setFormKey] = useState('');
  const [formTitle, setFormTitle] = useState('');
  const [generated, setGenerated] = useState<Record<string, unknown> | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);

  const handleGenerate = async () => {
    if (!prompt.trim()) {
      toast.error('请输入表单需求描述');
      return;
    }
    setBusy('gen');
    try {
      const res = await apiClient.request<Record<string, unknown>>('/ai-api/api/v1/ai/forms/generate', {
        method: 'POST',
        body: { tenant_id: tenantId || 'default', prompt: prompt.trim() },
      });
      setGenerated(res.data);
      const suggestedTitle = String(res.data?.title || prompt.trim().slice(0, 20));
      setFormTitle(suggestedTitle);
      setFormKey(`ai_form_${Date.now().toString(36)}`);
      toast.success('Schema 已生成，可直接一键保存为动态表单');
    } finally {
      setBusy(null);
    }
  };

  const handleSaveToForms = async () => {
    if (!generated || !tenantId) {
      toast.error('请先生成 Schema 并确保当前已登录租户');
      return;
    }
    setBusy('save');
    try {
      await apiClient.request('/iam-api/api/v1/forms/definitions', {
        method: 'POST',
        body: {
          tenant_id: tenantId,
          form_key: formKey.trim() || `ai_form_${Date.now().toString(36)}`,
          title: formTitle.trim() || 'AI 生成表单',
          category: 'GENERAL',
          json_schema: (generated.json_schema as Record<string, unknown>) || generated,
          ui_schema: (generated.ui_schema as Record<string, unknown>) || {},
        },
      });
      toast.success('已保存至「动态表单管理」');
    } finally {
      setBusy(null);
    }
  };

  const handleCopy = async () => {
    if (!generated) return;
    await navigator.clipboard.writeText(JSON.stringify(generated, null, 2));
    setCopied(true);
    window.setTimeout(() => setCopied(false), 1500);
  };

  return (
    <div className="ant-card space-y-4 p-5 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <div className="text-[13px] font-semibold text-slate-900">AI 智能表单生成（直连动态表单引擎）</div>
          <div className="text-[11px] text-slate-400">输入业务描述生成 JSON Schema，点击「一键保存」直接入库使用</div>
        </div>
        {generated && (
          <div className="flex gap-2">
            <Button
              size="sm"
              icon={copied ? <Check className="h-3.5 w-3.5 text-emerald-600" /> : <Copy className="h-3.5 w-3.5" />}
              onClick={() => void handleCopy()}
            >
              {copied ? '已复制' : '复制 JSON'}
            </Button>
            <Button
              size="sm"
              variant="primary"
              icon={<Save className="h-3.5 w-3.5" />}
              loading={busy === 'save'}
              onClick={() => void handleSaveToForms()}
            >
              一键保存为动态表单
            </Button>
          </div>
        )}
      </div>

      <div className="flex gap-2">
        <input
          className="ant-input flex-1"
          placeholder="描述表单需求（如：设备检修申请单，含设备编码、故障描述、紧急程度与计划完工时间）"
          value={prompt}
          onChange={(e) => setPrompt(e.target.value)}
        />
        <Button variant="primary" loading={busy === 'gen'} onClick={() => void handleGenerate()}>
          生成 Schema
        </Button>
      </div>

      {generated && (
        <div className="space-y-3">
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
            <label>
              <span className="mb-1 block text-slate-600">表单标题</span>
              <input className="ant-input w-full" value={formTitle} onChange={(e) => setFormTitle(e.target.value)} />
            </label>
            <label>
              <span className="mb-1 block text-slate-600">表单编码（form_key）</span>
              <input className="ant-input w-full font-mono" value={formKey} onChange={(e) => setFormKey(e.target.value)} />
            </label>
          </div>
          <pre className="max-h-[420px] overflow-auto rounded-md bg-slate-950 p-3.5 font-mono text-xs text-slate-100">
            {JSON.stringify(generated, null, 2)}
          </pre>
        </div>
      )}
    </div>
  );
};
