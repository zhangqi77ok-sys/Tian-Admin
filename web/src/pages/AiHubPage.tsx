import React, { useCallback, useEffect, useState } from 'react';
import { Check, Copy, X } from 'lucide-react';
import { Button } from '../components/ui/Button';
import { StatusTag } from '../components/ui/StatusTag';
import { toast } from '../components/ui/Toast';
import { useApp } from '../context/AppContext';
import { useDict } from '../context/DictContext';
import { apiClient } from '../lib/apiClient';

interface McpTool {
  name: string;
  description: string;
  required_permission: string;
  risk_level: string;
  requires_hitl: boolean;
}

interface HitlTicket {
  ticket_id: string;
  agent_id: string;
  acting_on_behalf_of: string;
  tool_name: string;
  status: string;
}

export const AiHubPage: React.FC = () => {
  const { session, currentUser } = useApp();
  const { tDict } = useDict();
  const tenantId = session?.effective_tenant_id || 't_default';
  const userId = currentUser?.id || 'u_admin';

  const [tab, setTab] = useState<'gateway' | 'rag' | 'mcp' | 'formgen'>('gateway');
  const [busy, setBusy] = useState<string | null>(null);
  const [copiedSchema, setCopiedSchema] = useState(false);

  const [prompt, setPrompt] = useState('');
  const [reply, setReply] = useState<Record<string, unknown> | null>(null);

  const [ragTitle, setRagTitle] = useState('');
  const [ragContent, setRagContent] = useState('');
  const [ragQuery, setRagQuery] = useState('');
  const [ragResults, setRagResults] = useState<Array<Record<string, unknown>>>([]);

  const [tools, setTools] = useState<McpTool[]>([]);
  const [tickets, setTickets] = useState<HitlTicket[]>([]);

  const [formPrompt, setFormPrompt] = useState('');
  const [generatedSchema, setGeneratedSchema] = useState<Record<string, unknown> | null>(null);

  const loadMcp = useCallback(async () => {
    const [tRes, hRes] = await Promise.all([
      apiClient.request<McpTool[]>('/ai-api/api/v1/ai/mcp/tools'),
      apiClient.request<HitlTicket[]>(`/ai-api/api/v1/ai/hitl?tenant_id=${encodeURIComponent(tenantId)}`),
    ]);
    setTools(tRes.data || []);
    setTickets(hRes.data || []);
  }, [tenantId]);

  useEffect(() => {
    if (tab === 'mcp') void loadMcp();
  }, [tab, loadMcp]);

  const handleCompletion = async () => {
    if (!prompt.trim()) return;
    setBusy('completion');
    try {
      const res = await apiClient.request<Record<string, unknown>>('/ai-api/api/v1/ai/completions', {
        method: 'POST',
        body: { tenant_id: tenantId, prompt, estimated_tokens: 128 },
      });
      setReply(res.data);
    } finally {
      setBusy(null);
    }
  };

  const handleRagIngest = async () => {
    if (!ragTitle.trim() || !ragContent.trim()) return;
    setBusy('rag-ingest');
    try {
      await apiClient.request('/ai-api/api/v1/ai/rag/ingest', {
        method: 'POST',
        body: { tenant_id: tenantId, source_id: `doc_${Date.now()}`, title: ragTitle, content: ragContent },
      });
      setRagTitle('');
      setRagContent('');
      toast.success('已入库');
    } finally {
      setBusy(null);
    }
  };

  const handleRagSearch = async () => {
    if (!ragQuery.trim()) return;
    setBusy('rag-search');
    try {
      const res = await apiClient.request<{ items: Array<Record<string, unknown>> }>(
        '/ai-api/api/v1/ai/rag/search',
        { method: 'POST', body: { tenant_id: tenantId, query: ragQuery, top_k: 5 } }
      );
      setRagResults(res.data.items || []);
    } finally {
      setBusy(null);
    }
  };

  const handleInvokeHighRiskTool = async () => {
    setBusy('mcp-invoke');
    try {
      await apiClient.request('/ai-api/api/v1/ai/mcp/invoke', {
        method: 'POST',
        body: {
          tenant_id: tenantId,
          agent_id: 'copilot-agent',
          acting_on_behalf_of: userId,
          human_permissions: ['forms:record:read', 'forms:record:write'],
          agent_tool_ceiling: ['forms.query', 'forms.batch_update'],
          request: {
            tool_name: 'forms.batch_update',
            arguments: { record_ids: ['rec_001', 'rec_002'], fields: { priority: 'HIGH' } },
          },
        },
      });
      toast.info('已提交人工确认');
      await loadMcp();
    } finally {
      setBusy(null);
    }
  };

  const handleResolveHitl = async (ticketId: string, decision: 'APPROVED' | 'REJECTED') => {
    setBusy(`hitl-${ticketId}`);
    try {
      await apiClient.request(`/ai-api/api/v1/ai/hitl/${ticketId}/resolve`, {
        method: 'POST',
        body: { tenant_id: tenantId, reviewer_id: userId, decision },
      });
      await loadMcp();
    } finally {
      setBusy(null);
    }
  };

  const handleGenerateForm = async () => {
    if (!formPrompt.trim()) return;
    setBusy('form-gen');
    try {
      const res = await apiClient.request<Record<string, unknown>>('/ai-api/api/v1/ai/forms/generate', {
        method: 'POST',
        body: { tenant_id: tenantId, prompt: formPrompt },
      });
      setGeneratedSchema(res.data);
    } finally {
      setBusy(null);
    }
  };

  const handleCopySchema = async () => {
    if (!generatedSchema) return;
    await navigator.clipboard.writeText(JSON.stringify(generatedSchema, null, 2));
    setCopiedSchema(true);
    window.setTimeout(() => setCopiedSchema(false), 1500);
  };

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-4">
          <h1 className="text-[16px] font-semibold tracking-tight text-slate-900">AI 中枢</h1>
          <div className="tian-segmented" role="tablist">
            <button type="button" role="tab" data-active={tab === 'gateway'} className="tian-seg-btn" onClick={() => setTab('gateway')}>
              模型网关
            </button>
            <button type="button" role="tab" data-active={tab === 'rag'} className="tian-seg-btn" onClick={() => setTab('rag')}>
              知识检索
            </button>
            <button type="button" role="tab" data-active={tab === 'mcp'} className="tian-seg-btn" onClick={() => setTab('mcp')}>
              MCP 审批
            </button>
            <button type="button" role="tab" data-active={tab === 'formgen'} className="tian-seg-btn" onClick={() => setTab('formgen')}>
              表单生成
            </button>
          </div>
        </div>
      </div>

      {tab === 'gateway' && (
        <div className="ant-card space-y-3 p-5 text-xs">
          <div className="text-[13px] font-semibold text-slate-900">推理调试</div>
          <textarea
            rows={4}
            className="ant-input w-full"
            placeholder="输入提示词"
            value={prompt}
            onChange={(e) => setPrompt(e.target.value)}
          />
          <div>
            <Button variant="primary" loading={busy === 'completion'} onClick={handleCompletion}>
              发送
            </Button>
          </div>
          {reply && (
            <pre className="overflow-auto rounded-md bg-slate-950 p-3.5 font-mono text-xs text-slate-100">
              {JSON.stringify(reply, null, 2)}
            </pre>
          )}
        </div>
      )}

      {tab === 'rag' && (
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
          <div className="ant-card space-y-3 p-5 text-xs">
            <div className="text-[13px] font-semibold text-slate-900">文档入库</div>
            <input className="ant-input w-full" value={ragTitle} onChange={(e) => setRagTitle(e.target.value)} placeholder="标题" />
            <textarea rows={5} className="ant-input w-full" value={ragContent} onChange={(e) => setRagContent(e.target.value)} placeholder="正文内容" />
            <Button variant="primary" loading={busy === 'rag-ingest'} onClick={handleRagIngest}>
              入库
            </Button>
          </div>
          <div className="ant-card space-y-3 p-5 text-xs">
            <div className="text-[13px] font-semibold text-slate-900">语义检索</div>
            <div className="flex gap-2">
              <input className="ant-input flex-1" value={ragQuery} onChange={(e) => setRagQuery(e.target.value)} placeholder="输入查询词" />
              <Button variant="primary" loading={busy === 'rag-search'} onClick={handleRagSearch}>
                检索
              </Button>
            </div>
            <div className="space-y-2">
              {ragResults.length === 0 ? (
                <div className="py-8 text-center text-slate-400">暂无数据</div>
              ) : (
                ragResults.map((it, idx) => (
                  <div key={idx} className="rounded-md border border-slate-200 p-3">
                    <div className="flex justify-between font-medium text-slate-900">
                      <span>{String(it.title)}</span>
                      <span className="font-mono text-slate-500">{String(it.score)}</span>
                    </div>
                    <p className="mt-1 text-slate-600">{String(it.content)}</p>
                  </div>
                ))
              )}
            </div>
          </div>
        </div>
      )}

      {tab === 'mcp' && (
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
          <div className="ant-card space-y-3 p-5 text-xs">
            <div className="flex items-center justify-between">
              <span className="text-[13px] font-semibold text-slate-900">MCP 工具</span>
              <Button size="sm" variant="primary" loading={busy === 'mcp-invoke'} onClick={handleInvokeHighRiskTool}>
                测试高危调用
              </Button>
            </div>
            {tools.map((t) => {
              const risk = tDict('risk_level', t.risk_level);
              return (
                <div key={t.name} className="rounded-md border border-slate-200 p-3">
                  <div className="flex items-center justify-between">
                    <span className="font-mono font-medium text-slate-900">{t.name}</span>
                    <StatusTag tone={risk.tone}>{risk.label}</StatusTag>
                  </div>
                  <p className="mt-1 text-slate-500">{t.description}</p>
                </div>
              );
            })}
          </div>

          <div className="ant-card space-y-3 p-5 text-xs">
            <div className="text-[13px] font-semibold text-slate-900">人工确认队列</div>
            {tickets.length === 0 ? (
              <div className="py-8 text-center text-slate-400">暂无数据</div>
            ) : (
              tickets.map((tk) => {
                const st = tDict('ai_hitl_status', tk.status);
                return (
                  <div key={tk.ticket_id} className="rounded-md border border-slate-200 p-3">
                    <div className="flex items-center justify-between">
                      <span className="font-mono font-medium text-slate-900">{tk.tool_name}</span>
                      <StatusTag tone={st.tone} dot>
                        {st.label}
                      </StatusTag>
                    </div>
                    <div className="mt-1 text-slate-500">
                      {tk.agent_id} · {tk.acting_on_behalf_of}
                    </div>
                    {tk.status === 'PENDING' && (
                      <div className="mt-2.5 flex gap-2">
                        <Button
                          size="sm"
                          variant="primary"
                          icon={<Check className="h-3 w-3" />}
                          loading={busy === `hitl-${tk.ticket_id}`}
                          onClick={() => handleResolveHitl(tk.ticket_id, 'APPROVED')}
                        >
                          批准
                        </Button>
                        <Button
                          size="sm"
                          variant="danger"
                          icon={<X className="h-3 w-3" />}
                          loading={busy === `hitl-${tk.ticket_id}`}
                          onClick={() => handleResolveHitl(tk.ticket_id, 'REJECTED')}
                        >
                          驳回
                        </Button>
                      </div>
                    )}
                  </div>
                );
              })
            )}
          </div>
        </div>
      )}

      {tab === 'formgen' && (
        <div className="ant-card space-y-3 p-5 text-xs">
          <div className="flex items-center justify-between">
            <span className="text-[13px] font-semibold text-slate-900">Schema 生成</span>
            {generatedSchema && (
              <Button
                size="sm"
                icon={copiedSchema ? <Check className="h-3.5 w-3.5 text-emerald-600" /> : <Copy className="h-3.5 w-3.5" />}
                onClick={handleCopySchema}
              >
                {copiedSchema ? '已复制' : '复制'}
              </Button>
            )}
          </div>
          <div className="flex gap-2">
            <input
              className="ant-input flex-1"
              value={formPrompt}
              onChange={(e) => setFormPrompt(e.target.value)}
              placeholder="描述表单需求（如：费用报销单，含金额与优先级）"
            />
            <Button variant="primary" loading={busy === 'form-gen'} onClick={handleGenerateForm}>
              生成
            </Button>
          </div>
          {generatedSchema && (
            <pre className="overflow-auto rounded-md bg-slate-950 p-3.5 font-mono text-xs text-slate-100">
              {JSON.stringify(generatedSchema, null, 2)}
            </pre>
          )}
        </div>
      )}
    </div>
  );
};
