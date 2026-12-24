import React, { useCallback, useEffect, useState } from 'react';
import { Bot, Check, FileSpreadsheet, Search, ShieldAlert, Sparkles, X } from 'lucide-react';
import { Button } from '../components/ui/Button';
import { StatusTag } from '../components/ui/StatusTag';
import { useApp } from '../context/AppContext';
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
  arguments: Record<string, unknown>;
}

export const AiHubPage: React.FC = () => {
  const { session, currentUser } = useApp();
  const tenantId = session?.effective_tenant_id || 't_default';
  const userId = currentUser?.id || 'u_admin';

  const [tab, setTab] = useState<'gateway' | 'rag' | 'mcp' | 'formgen'>('gateway');
  const [notice, setNotice] = useState<string | null>(null);

  // Model Gateway
  const [prompt, setPrompt] = useState('请总结本月高风险审批单的共同特征');
  const [reply, setReply] = useState<Record<string, unknown> | null>(null);

  // RAG
  const [ragTitle, setRagTitle] = useState('差旅报销规范');
  const [ragContent, setRagContent] = useState('单笔差旅住宿超过 800 元需部门总监审批。');
  const [ragQuery, setRagQuery] = useState('差旅住宿超过多少需要审批');
  const [ragResults, setRagResults] = useState<Array<Record<string, unknown>>>([]);

  // MCP & HITL
  const [tools, setTools] = useState<McpTool[]>([]);
  const [tickets, setTickets] = useState<HitlTicket[]>([]);

  // Text-to-Formily
  const [formPrompt, setFormPrompt] = useState('生成一个费用报销单，包含金额和优先级');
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
    if (tab === 'mcp') {
      void loadMcp();
    }
  }, [tab, loadMcp]);

  const handleCompletion = async () => {
    const res = await apiClient.request<Record<string, unknown>>('/ai-api/api/v1/ai/completions', {
      method: 'POST',
      body: { tenant_id: tenantId, prompt, estimated_tokens: 128 },
    });
    setReply(res.data);
  };

  const handleRagIngest = async () => {
    await apiClient.request('/ai-api/api/v1/ai/rag/ingest', {
      method: 'POST',
      body: {
        tenant_id: tenantId,
        source_id: `doc_${Date.now()}`,
        title: ragTitle,
        content: ragContent,
      },
    });
    setNotice('文档已按当前租户强隔离入库向量索引');
  };

  const handleRagSearch = async () => {
    const res = await apiClient.request<{ items: Array<Record<string, unknown>> }>('/ai-api/api/v1/ai/rag/search', {
      method: 'POST',
      body: { tenant_id: tenantId, query: ragQuery, top_k: 5 },
    });
    setRagResults(res.data.items || []);
  };

  const handleInvokeHighRiskTool = async () => {
    const res = await apiClient.request<Record<string, unknown>>('/ai-api/api/v1/ai/mcp/invoke', {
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
    setNotice(`高危 MCP 工具已挂起等待人工审批：${String(res.data.status)} (Ticket: ${String(res.data.hitl_ticket_id || '-')})`);
    await loadMcp();
  };

  const handleResolveHitl = async (ticketId: string, decision: 'APPROVED' | 'REJECTED') => {
    await apiClient.request(`/ai-api/api/v1/ai/hitl/${ticketId}/resolve`, {
      method: 'POST',
      body: { tenant_id: tenantId, reviewer_id: userId, decision },
    });
    setNotice(`HITL 审批单 ${ticketId.slice(0, 8)} 已${decision === 'APPROVED' ? '批准并续跑' : '驳回'}`);
    await loadMcp();
  };

  const handleGenerateForm = async () => {
    const res = await apiClient.request<Record<string, unknown>>('/ai-api/api/v1/ai/forms/generate', {
      method: 'POST',
      body: { tenant_id: tenantId, prompt: formPrompt },
    });
    setGeneratedSchema(res.data);
  };

  return (
    <div className="space-y-4">
      <div className="ant-card flex flex-wrap items-center justify-between gap-3 p-4">
        <div>
          <h1 className="flex items-center gap-2 text-base font-semibold text-black/88">
            <Sparkles className="h-4 w-4 text-violet-600" />
            AI 智能中枢（L2 可插拔模块）
          </h1>
          <p className="mt-0.5 text-xs text-black/55">
            多模型配额网关 · 租户强隔离 RAG 知识库 · MCP 零信任 OBO 与 HITL 人工确认 · 自然语言生成表单
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <Button variant={tab === 'gateway' ? 'primary' : 'default'} icon={<Bot className="h-3.5 w-3.5" />} onClick={() => setTab('gateway')}>
            模型网关
          </Button>
          <Button variant={tab === 'rag' ? 'primary' : 'default'} icon={<Search className="h-3.5 w-3.5" />} onClick={() => setTab('rag')}>
            多租户 RAG
          </Button>
          <Button variant={tab === 'mcp' ? 'primary' : 'default'} icon={<ShieldAlert className="h-3.5 w-3.5" />} onClick={() => setTab('mcp')}>
            MCP & HITL
          </Button>
          <Button variant={tab === 'formgen' ? 'primary' : 'default'} icon={<FileSpreadsheet className="h-3.5 w-3.5" />} onClick={() => setTab('formgen')}>
            AI 生成表单
          </Button>
        </div>
      </div>

      {notice && (
        <div className="rounded border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs text-emerald-800">
          {notice}
        </div>
      )}

      {tab === 'gateway' && (
        <div className="ant-card space-y-3 p-4 text-xs">
          <h2 className="text-sm font-medium">多模型路由与租户 Token 配额测试</h2>
          <textarea rows={3} className="ant-input w-full" value={prompt} onChange={(e) => setPrompt(e.target.value)} />
          <Button variant="primary" onClick={handleCompletion}>
            发送推理请求（扣减租户配额）
          </Button>
          {reply && (
            <pre className="overflow-auto rounded bg-slate-950 p-3 font-mono text-xs text-emerald-300">
              {JSON.stringify(reply, null, 2)}
            </pre>
          )}
        </div>
      )}

      {tab === 'rag' && (
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
          <div className="ant-card space-y-3 p-4 text-xs">
            <h2 className="text-sm font-medium">知识文档入库（按 tenant_id 强制隔离）</h2>
            <input className="ant-input w-full" value={ragTitle} onChange={(e) => setRagTitle(e.target.value)} placeholder="文档标题" />
            <textarea rows={4} className="ant-input w-full" value={ragContent} onChange={(e) => setRagContent(e.target.value)} />
            <Button variant="primary" onClick={handleRagIngest}>
              入库向量索引
            </Button>
          </div>
          <div className="ant-card space-y-3 p-4 text-xs">
            <h2 className="text-sm font-medium">租户隔离语义检索</h2>
            <div className="flex gap-2">
              <input className="ant-input flex-1" value={ragQuery} onChange={(e) => setRagQuery(e.target.value)} />
              <Button variant="primary" onClick={handleRagSearch}>
                检索
              </Button>
            </div>
            <div className="space-y-2">
              {ragResults.map((it, idx) => (
                <div key={idx} className="rounded border border-black/10 p-2.5">
                  <div className="flex justify-between font-medium">
                    <span>{String(it.title)}</span>
                    <span className="font-mono text-blue-600">score: {String(it.score)}</span>
                  </div>
                  <p className="mt-1 text-black/65">{String(it.content)}</p>
                </div>
              ))}
            </div>
          </div>
        </div>
      )}

      {tab === 'mcp' && (
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
          <div className="ant-card space-y-3 p-4 text-xs">
            <div className="flex items-center justify-between">
              <h2 className="text-sm font-medium">已注册 MCP 工具（OBO 权限天花板）</h2>
              <Button variant="primary" size="sm" onClick={handleInvokeHighRiskTool}>
                模拟高危 AI 调用（触发 HITL）
              </Button>
            </div>
            {tools.map((t) => (
              <div key={t.name} className="rounded border border-black/10 p-2.5">
                <div className="flex items-center justify-between">
                  <span className="font-mono font-semibold">{t.name}</span>
                  <StatusTag tone={t.requires_hitl ? 'orange' : 'green'}>
                    {t.requires_hitl ? '需人工确认 HITL' : '低风险直通'}
                  </StatusTag>
                </div>
                <p className="mt-1 text-black/60">{t.description}</p>
              </div>
            ))}
          </div>

          <div className="ant-card space-y-3 p-4 text-xs">
            <h2 className="text-sm font-medium">HITL 人工确认挂起队列</h2>
            {tickets.length === 0 ? (
              <p className="text-black/45">暂无挂起的 AI 高危操作工单。</p>
            ) : (
              tickets.map((tk) => (
                <div key={tk.ticket_id} className="rounded border border-black/10 p-2.5">
                  <div className="flex items-center justify-between">
                    <span className="font-mono font-semibold">{tk.tool_name}</span>
                    <StatusTag
                      tone={tk.status === 'PENDING' ? 'orange' : tk.status === 'APPROVED' ? 'green' : 'red'}
                    >
                      {tk.status}
                    </StatusTag>
                  </div>
                  <div className="mt-1 text-black/55">
                    Agent: {tk.agent_id} · 委托人: {tk.acting_on_behalf_of}
                  </div>
                  {tk.status === 'PENDING' && (
                    <div className="mt-2 flex gap-2">
                      <Button size="sm" variant="primary" icon={<Check className="h-3 w-3" />} onClick={() => handleResolveHitl(tk.ticket_id, 'APPROVED')}>
                        批准续跑
                      </Button>
                      <Button size="sm" variant="danger" icon={<X className="h-3 w-3" />} onClick={() => handleResolveHitl(tk.ticket_id, 'REJECTED')}>
                        驳回
                      </Button>
                    </div>
                  )}
                </div>
              ))
            )}
          </div>
        </div>
      )}

      {tab === 'formgen' && (
        <div className="ant-card space-y-3 p-4 text-xs">
          <h2 className="text-sm font-medium">自然语言生成 Formily JSON Schema + 弹性槽位映射</h2>
          <div className="flex gap-2">
            <input className="ant-input flex-1" value={formPrompt} onChange={(e) => setFormPrompt(e.target.value)} />
            <Button variant="primary" onClick={handleGenerateForm}>
              生成 Schema
            </Button>
          </div>
          {generatedSchema && (
            <pre className="overflow-auto rounded bg-slate-950 p-3 font-mono text-xs text-emerald-300">
              {JSON.stringify(generatedSchema, null, 2)}
            </pre>
          )}
        </div>
      )}
    </div>
  );
};
