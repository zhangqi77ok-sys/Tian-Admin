import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Bot, BookOpen, Check, MessageSquarePlus, Send, ShieldAlert, Wrench, X } from 'lucide-react';
import { Button } from '../ui/Button';
import { StatusTag } from '../ui/StatusTag';
import { toast } from '../ui/Toast';
import { useApp } from '../../context/AppContext';
import { apiClient } from '../../lib/apiClient';

interface SessionItem {
  id: string;
  title: string;
  provider_id?: string | null;
  enable_rag: boolean;
  enabled_tools: string[];
  total_tokens: number;
}

interface ProviderOption {
  id: string;
  name: string;
  model_name: string;
  is_default: boolean;
}

interface ToolOption {
  name: string;
  description: string;
  risk_level: string;
  requires_hitl: boolean;
}

interface ChatBubble {
  id: string;
  role: 'user' | 'assistant' | 'tool' | 'hitl';
  content: string;
  meta?: string;
  status?: string;
  ticketId?: string;
  citations?: Array<{ doc_id: string; title: string; score: number }>;
}

export const AiChatPanel: React.FC = () => {
  const { session, currentUser } = useApp();
  const tenantId = session?.effective_tenant_id || 'default';
  const userId = currentUser?.id || 'u_admin';

  const [sessions, setSessions] = useState<SessionItem[]>([]);
  const [activeId, setActiveId] = useState<string>('');
  const [providers, setProviders] = useState<ProviderOption[]>([]);
  const [providerId, setProviderId] = useState<string>('');
  const [tools, setTools] = useState<ToolOption[]>([]);
  const [selectedTools, setSelectedTools] = useState<string[]>([
    'iot.list_devices',
    'iot.list_alarms',
    'forms.list_definitions',
  ]);
  const [enableRag, setEnableRag] = useState(true);
  const [messages, setMessages] = useState<ChatBubble[]>([]);
  const [input, setInput] = useState('');
  const [streaming, setStreaming] = useState(false);
  const bottomRef = useRef<HTMLDivElement | null>(null);

  const loadMeta = useCallback(async () => {
    const [sRes, pRes, rRes] = await Promise.all([
      apiClient.request<SessionItem[]>('/ai-api/api/v1/ai/sessions', { silentError: true }),
      apiClient.request<ProviderOption[]>('/ai-api/api/v1/ai/providers', { silentError: true }),
      apiClient.request<{ tools: ToolOption[] }>('/ai-api/api/v1/ai/harness/registry', {
        silentError: true,
      }),
    ]);
    const sessList = sRes.data || [];
    setSessions(sessList);
    if (!activeId && sessList.length > 0) {
      setActiveId(sessList[0].id);
    }
    const provList = pRes.data || [];
    setProviders(provList);
    if (!providerId && provList.length > 0) {
      const def = provList.find((p) => p.is_default) || provList[0];
      setProviderId(def.id);
    }
    setTools(rRes.data?.tools || []);
  }, [activeId, providerId]);

  useEffect(() => {
    void loadMeta();
  }, [loadMeta]);

  const loadEvents = useCallback(async (sid: string) => {
    if (!sid) {
      setMessages([]);
      return;
    }
    const res = await apiClient.request<
      Array<{ seq: number; event_type: string; payload: Record<string, unknown> }>
    >(`/ai-api/api/v1/ai/sessions/${sid}/events`, { silentError: true });
    const bubbles: ChatBubble[] = [];
    for (const ev of res.data || []) {
      if (ev.event_type === 'USER_MESSAGE') {
        bubbles.push({ id: `u-${ev.seq}`, role: 'user', content: String(ev.payload.content || '') });
      } else if (ev.event_type === 'ASSISTANT_MESSAGE') {
        bubbles.push({
          id: `a-${ev.seq}`,
          role: 'assistant',
          content: String(ev.payload.content || ''),
          citations: (ev.payload.citations as ChatBubble['citations']) || [],
        });
      } else if (ev.event_type === 'TOOL_RESULT') {
        bubbles.push({
          id: `t-${ev.seq}`,
          role: 'tool',
          content: `工具 ${String(ev.payload.tool || '')}`,
          status: String(ev.payload.status || ''),
        });
      } else if (ev.event_type === 'HITL_PAUSED') {
        bubbles.push({
          id: `h-${ev.seq}`,
          role: 'hitl',
          content: `高危工具「${String(ev.payload.tool || '')}」等待人工审批`,
          ticketId: String(ev.payload.ticket_id || ''),
          status: 'PENDING',
        });
      }
    }
    setMessages(bubbles);
  }, []);

  useEffect(() => {
    if (activeId) void loadEvents(activeId);
  }, [activeId, loadEvents]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages]);

  const handleCreateSession = async (): Promise<string | null> => {
    const res = await apiClient.request<SessionItem>('/ai-api/api/v1/ai/sessions', {
      method: 'POST',
      body: {
        title: input.trim().slice(0, 20) || '新对话',
        provider_id: providerId || null,
        enable_rag: enableRag,
        enabled_tools: selectedTools,
      },
    });
    const created = res.data;
    setSessions((prev) => [created, ...prev]);
    setActiveId(created.id);
    setMessages([]);
    return created.id;
  };

  const toggleTool = (name: string) => {
    setSelectedTools((prev) =>
      prev.includes(name) ? prev.filter((item) => item !== name) : [...prev, name]
    );
  };

  const handleSend = async () => {
    const text = input.trim();
    if (!text || streaming) return;
    if (providers.length === 0) {
      toast.error('请先在「模型渠道」中配置至少一个模型接口');
      return;
    }

    let sid = activeId;
    if (!sid) {
      const created = await handleCreateSession();
      if (!created) return;
      sid = created;
    }

    setInput('');
    const assistantId = `stream-${Date.now()}`;
    setMessages((prev) => [
      ...prev,
      { id: `u-${Date.now()}`, role: 'user', content: text },
      { id: assistantId, role: 'assistant', content: '' },
    ]);
    setStreaming(true);

    try {
      const ctx = apiClient.getContext();
      const headers: Record<string, string> = { 'Content-Type': 'application/json' };
      if (ctx.accessToken) headers.Authorization = `Bearer ${ctx.accessToken}`;
      if (ctx.tenantId) headers['X-Tenant-Id'] = ctx.tenantId;

      const resp = await window.fetch(`/ai-api/api/v1/ai/sessions/${sid}/chat`, {
        method: 'POST',
        headers,
        body: JSON.stringify({
          message: text,
          provider_id: providerId || null,
          enable_rag: enableRag,
          enabled_tools: selectedTools,
        }),
      });
      if (!resp.ok || !resp.body) {
        const errText = await resp.text();
        setMessages((prev) =>
          prev.map((m) => (m.id === assistantId ? { ...m, content: `请求失败: ${errText}` } : m))
        );
        return;
      }

      const reader = resp.body.getReader();
      const decoder = new TextDecoder('utf-8');
      let buffer = '';
      let currentEvent = 'message';

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const lines = buffer.split('\n');
        buffer = lines.pop() || '';

        for (const raw of lines) {
          const line = raw.trim();
          if (line.startsWith('event:')) {
            currentEvent = line.slice(6).trim();
          } else if (line.startsWith('data:')) {
            const payloadStr = line.slice(5).trim();
            if (!payloadStr) continue;
            try {
              const data = JSON.parse(payloadStr) as Record<string, unknown>;
              if (currentEvent === 'token' && data.delta) {
                setMessages((prev) =>
                  prev.map((m) =>
                    m.id === assistantId ? { ...m, content: m.content + String(data.delta) } : m
                  )
                );
              } else if (currentEvent === 'tool_start') {
                setMessages((prev) => [
                  ...prev,
                  {
                    id: `ts-${Date.now()}-${Math.random()}`,
                    role: 'tool',
                    content: `正在调用工具：${String(data.tool || '')}`,
                    status: 'RUNNING',
                  },
                ]);
              } else if (currentEvent === 'tool_result') {
                setMessages((prev) => [
                  ...prev,
                  {
                    id: `tr-${Date.now()}-${Math.random()}`,
                    role: 'tool',
                    content: `工具完成：${String(data.tool || '')}`,
                    status: String(data.status || 'COMPLETED'),
                    meta: data.error ? String(data.error) : undefined,
                  },
                ]);
              } else if (currentEvent === 'hitl_paused') {
                setMessages((prev) => [
                  ...prev,
                  {
                    id: `ht-${Date.now()}`,
                    role: 'hitl',
                    content: `高危操作「${String(data.tool || '')}」已挂起，请人工复核`,
                    ticketId: String(data.ticket_id || ''),
                    status: 'PENDING',
                  },
                ]);
              } else if (currentEvent === 'done') {
                const cites = (data.citations as ChatBubble['citations']) || [];
                setMessages((prev) =>
                  prev.map((m) =>
                    m.id === assistantId
                      ? {
                          ...m,
                          citations: cites,
                          meta: `步数 ${String(data.steps || 1)} · Token ${String(data.total_tokens || 0)}`,
                        }
                      : m
                  )
                );
              } else if (currentEvent === 'error') {
                toast.error(String(data.message || '对话执行出错'));
                setMessages((prev) =>
                  prev.map((m) =>
                    m.id === assistantId && !m.content
                      ? { ...m, content: `⚠️ ${String(data.message || '执行出错')}` }
                      : m
                  )
                );
              }
            } catch {
              // ignore malformed SSE chunk
            }
          }
        }
      }
    } finally {
      setStreaming(false);
    }
  };

  const handleResolveHitl = async (ticketId: string, decision: 'APPROVED' | 'REJECTED') => {
    await apiClient.request(`/ai-api/api/v1/ai/hitl/${ticketId}/resolve`, {
      method: 'POST',
      body: { tenant_id: tenantId, reviewer_id: userId, decision },
    });
    setMessages((prev) =>
      prev.map((m) => (m.ticketId === ticketId ? { ...m, status: decision } : m))
    );
    toast.success(decision === 'APPROVED' ? '已批准执行' : '已驳回请求');
  };

  return (
    <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
      {/* 左侧会话列表 */}
      <div className="ant-card flex flex-col p-3 lg:col-span-3">
        <Button
          variant="primary"
          size="sm"
          icon={<MessageSquarePlus className="h-3.5 w-3.5" />}
          onClick={() => void handleCreateSession()}
        >
          新建对话
        </Button>
        <div className="mt-3 max-h-[520px] space-y-1.5 overflow-y-auto">
          {sessions.length === 0 ? (
            <div className="py-10 text-center text-xs text-slate-400">暂无会话，直接提问即可开始</div>
          ) : (
            sessions.map((s) => (
              <button
                key={s.id}
                type="button"
                onClick={() => setActiveId(s.id)}
                className={`w-full rounded-md px-2.5 py-2 text-left text-xs transition ${
                  activeId === s.id
                    ? 'bg-blue-50 font-medium text-[#1677ff]'
                    : 'text-slate-700 hover:bg-slate-50'
                }`}
              >
                <div className="truncate">{s.title}</div>
                <div className="mt-0.5 text-[10px] text-slate-400">累计 {s.total_tokens} tokens</div>
              </button>
            ))
          )}
        </div>
      </div>

      {/* 右侧 SSE 流式对话区 */}
      <div className="ant-card flex min-h-[560px] flex-col p-4 lg:col-span-9">
        {/* 顶部工具与模型切换条 */}
        <div className="flex flex-wrap items-center gap-2 border-b border-slate-100 pb-3 text-xs">
          <select
            className="ant-input w-48 text-xs"
            value={providerId}
            onChange={(e) => setProviderId(e.target.value)}
          >
            {providers.length === 0 ? (
              <option value="">未配置模型渠道</option>
            ) : (
              providers.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name} ({p.model_name})
                </option>
              ))
            )}
          </select>

          <label className="inline-flex cursor-pointer items-center gap-1 rounded border border-slate-200 px-2 py-1 text-[11px] text-slate-700">
            <input
              type="checkbox"
              checked={enableRag}
              onChange={(e) => setEnableRag(e.target.checked)}
            />
            <BookOpen className="h-3 w-3 text-[#1677ff]" />
            知识库问答
          </label>

          <div className="flex flex-wrap items-center gap-1.5">
            {tools.map((t) => {
              const checked = selectedTools.includes(t.name);
              return (
                <button
                  key={t.name}
                  type="button"
                  title={t.description}
                  onClick={() => toggleTool(t.name)}
                  className={`inline-flex items-center gap-1 rounded border px-2 py-1 text-[11px] transition ${
                    checked
                      ? 'border-[#1677ff] bg-blue-50 text-[#1677ff]'
                      : 'border-slate-200 text-slate-500 hover:bg-slate-50'
                  }`}
                >
                  <Wrench className="h-3 w-3" />
                  {t.name}
                  {t.requires_hitl && <span className="text-[10px] text-amber-600">审</span>}
                </button>
              );
            })}
          </div>
        </div>

        {/* 消息流 */}
        <div className="flex-1 space-y-3 overflow-y-auto py-4 text-xs">
          {messages.length === 0 ? (
            <div className="flex h-full flex-col items-center justify-center gap-2 text-slate-400">
              <Bot className="h-8 w-8 text-slate-300" />
              <span>已接入 12 步 Agent Harness 安全管道，可查设备、告警、表单并自动引用知识库</span>
            </div>
          ) : (
            messages.map((m) => {
              if (m.role === 'tool') {
                return (
                  <div
                    key={m.id}
                    className="flex items-center gap-2 rounded-md border border-slate-200 bg-slate-50 px-3 py-1.5 text-[11px] text-slate-600"
                  >
                    <Wrench className="h-3.5 w-3.5 text-slate-400" />
                    <span>{m.content}</span>
                    {m.status && <StatusTag tone={m.status === 'COMPLETED' ? 'green' : m.status === 'DENIED' ? 'red' : 'blue'}>{m.status}</StatusTag>}
                    {m.meta && <span className="truncate text-rose-500">{m.meta}</span>}
                  </div>
                );
              }
              if (m.role === 'hitl') {
                return (
                  <div
                    key={m.id}
                    className="rounded-lg border border-amber-200 bg-amber-50/70 p-3 text-xs text-slate-800"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="inline-flex items-center gap-1.5 font-semibold text-amber-800">
                        <ShieldAlert className="h-4 w-4" />
                        {m.content}
                      </span>
                      <StatusTag tone={m.status === 'APPROVED' ? 'green' : m.status === 'REJECTED' ? 'red' : 'orange'}>
                        {m.status}
                      </StatusTag>
                    </div>
                    {m.status === 'PENDING' && m.ticketId && (
                      <div className="mt-2.5 flex gap-2">
                        <Button
                          size="sm"
                          variant="primary"
                          icon={<Check className="h-3 w-3" />}
                          onClick={() => void handleResolveHitl(m.ticketId!, 'APPROVED')}
                        >
                          批准执行
                        </Button>
                        <Button
                          size="sm"
                          variant="danger"
                          icon={<X className="h-3 w-3" />}
                          onClick={() => void handleResolveHitl(m.ticketId!, 'REJECTED')}
                        >
                          驳回
                        </Button>
                      </div>
                    )}
                  </div>
                );
              }
              return (
                <div
                  key={m.id}
                  className={`flex ${m.role === 'user' ? 'justify-end' : 'justify-start'}`}
                >
                  <div
                    className={`max-w-[82%] rounded-xl px-3.5 py-2.5 leading-relaxed whitespace-pre-wrap ${
                      m.role === 'user'
                        ? 'bg-[#1677ff] text-white'
                        : 'border border-slate-200 bg-white text-slate-800'
                    }`}
                  >
                    {m.content || (streaming ? '思考中...' : '')}
                    {m.citations && m.citations.length > 0 && (
                      <div className="mt-2 flex flex-wrap gap-1 border-t border-slate-100 pt-1.5">
                        {m.citations.map((c, i) => (
                          <span
                            key={`${c.doc_id}-${i}`}
                            className="rounded bg-blue-50 px-1.5 py-0.5 text-[10px] text-[#1677ff]"
                          >
                            引用：《{c.title}》
                          </span>
                        ))}
                      </div>
                    )}
                    {m.meta && <div className="mt-1.5 text-[10px] text-slate-400">{m.meta}</div>}
                  </div>
                </div>
              );
            })
          )}
          <div ref={bottomRef} />
        </div>

        {/* 底部输入栏 */}
        <div className="flex items-end gap-2 border-t border-slate-100 pt-3">
          <textarea
            rows={2}
            className="ant-input flex-1 text-xs"
            placeholder="输入问题，例如：帮我查最近有哪些高温告警？或根据应急预案怎么处置？（Ctrl+Enter 发送）"
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => {
              if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') {
                e.preventDefault();
                void handleSend();
              }
            }}
          />
          <Button
            variant="primary"
            icon={<Send className="h-3.5 w-3.5" />}
            loading={streaming}
            onClick={() => void handleSend()}
          >
            发送
          </Button>
        </div>
      </div>
    </div>
  );
};
