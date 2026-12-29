import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  Bot,
  BookOpen,
  Brain,
  Check,
  ImagePlus,
  MessageSquarePlus,
  Send,
  ShieldAlert,
  Wrench,
  X,
  Zap,
} from 'lucide-react';
import { Button } from '../ui/Button';
import { StatusTag } from '../ui/StatusTag';
import { toast } from '../ui/Toast';
import { useApp } from '../../context/AppContext';
import { apiClient } from '../../lib/apiClient';
import { AiChartBlock, type ChartSpec } from './AiChartBlock';
import { MarkdownView } from './MarkdownView';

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

interface AgentOption {
  id: string;
  name: string;
  avatar?: string;
  role: string;
  allowed_tools: string[];
  category: string;
  enabled: boolean;
  opener?: string;
  welcome_message?: string;
  starters?: string[];
}

interface ToolStep {
  id: string;
  tool: string;
  status: string;
  error?: string;
}

interface OrchestrationStep {
  id: string;
  kind: 'decision' | 'subagent';
  round: number;
  label: string;
  status: string;
  isDynamic?: boolean;
  role?: string;
  allowedTools?: string[];
  tokensUsed?: number;
  stepsUsed?: number;
  detail?: string;
}

interface ChatBubble {
  id: string;
  role: 'user' | 'assistant' | 'hitl';
  content: string;
  thinking?: string;
  toolSteps?: ToolStep[];
  orchestrationSteps?: OrchestrationStep[];
  charts?: ChartSpec[];
  images?: string[];
  meta?: string;
  status?: string;
  ticketId?: string;
  citations?: Array<{ doc_id: string; title: string; score: number }>;
}

const STATUS_ZH: Record<string, { label: string; tone: 'green' | 'red' | 'blue' | 'orange' | 'default' }> = {
  RUNNING: { label: '调用中', tone: 'blue' },
  COMPLETED: { label: '已完成', tone: 'green' },
  DENIED: { label: '无权限拦截', tone: 'red' },
  ERROR: { label: '执行失败', tone: 'red' },
  TIMEOUT: { label: '执行超时', tone: 'orange' },
  PENDING: { label: '待人工审批', tone: 'orange' },
  APPROVED: { label: '已批准', tone: 'green' },
  REJECTED: { label: '已驳回', tone: 'red' },
};

export const AiChatPanel: React.FC = () => {
  const { session, currentUser } = useApp();
  const tenantId = session?.effective_tenant_id || 'default';
  const userId = currentUser?.id || 'u_admin';

  const [sessions, setSessions] = useState<SessionItem[]>([]);
  const [activeId, setActiveId] = useState<string>(() => {
    try {
      return window.localStorage.getItem('tian_ai_active_session') || '';
    } catch {
      return '';
    }
  });
  const selectSession = useCallback((sid: string) => {
    setActiveId(sid);
    try {
      if (sid) window.localStorage.setItem('tian_ai_active_session', sid);
      else window.localStorage.removeItem('tian_ai_active_session');
    } catch {
      // ignore storage errors
    }
  }, []);
  const [providers, setProviders] = useState<ProviderOption[]>([]);
  const [providerId, setProviderId] = useState<string>('');
  const [agents, setAgents] = useState<AgentOption[]>([]);
  // 可选指定具体专家 Agent；为空字符串表示“通用智能助手（主 Agent 自动发现并按需下发专家）”
  const [selectedAgentId, setSelectedAgentId] = useState<string>('');
  // 输入框 @ 单次临时唤起专家（仅作用于当前这条消息，不切换整场会话）
  const [mentionAgentId, setMentionAgentId] = useState<string>('');
  const [showMentionMenu, setShowMentionMenu] = useState(false);
  const [tools, setTools] = useState<ToolOption[]>([]);
  const [enableRag, setEnableRag] = useState(true);
  // 默认关闭长思考链，让 Qwen3.5 等推理模型在 T4 上秒级响应
  const [enableThinking, setEnableThinking] = useState(false);
  // 主从多智能体编排模式：主 Agent 分析拆解 → 委派/动态新建子 Agent → 评估继续或收尾
  const [multiAgentMode, setMultiAgentMode] = useState(false);
  const [pendingImages, setPendingImages] = useState<string[]>([]);
  const [messages, setMessages] = useState<ChatBubble[]>([]);
  const [input, setInput] = useState('');
  const [streaming, setStreaming] = useState(false);
  const bottomRef = useRef<HTMLDivElement | null>(null);
  // 10-year React pattern: refs to prevent async stale-response & optimistic-write races
  const streamingRef = useRef(false);
  const skipLoadForSessionRef = useRef<string | null>(null);
  const loadSeqRef = useRef(0);
  const activeIdRef = useRef(activeId);
  activeIdRef.current = activeId;

  const refreshSessions = useCallback(async () => {
    const sRes = await apiClient.request<SessionItem[]>('/ai-api/api/v1/ai/sessions', {
      silentError: true,
    });
    const sessList = sRes.data || [];
    setSessions(sessList);
    return sessList;
  }, []);

  // 仅挂载时拉取一次元信息，避免切换会话时反复重拉 providers / registry 造成闪烁与竞态
  useEffect(() => {
    let cancelled = false;
    void (async () => {
      const [sRes, pRes, rRes, aRes] = await Promise.all([
        apiClient.request<SessionItem[]>('/ai-api/api/v1/ai/sessions', { silentError: true }),
        apiClient.request<ProviderOption[]>('/ai-api/api/v1/ai/providers', { silentError: true }),
        apiClient.request<{ tools: ToolOption[] }>('/ai-api/api/v1/ai/harness/registry', {
          silentError: true,
        }),
        apiClient.request<AgentOption[]>('/ai-api/api/v1/ai/agents?only_enabled=true', {
          silentError: true,
        }),
      ]);
      if (cancelled) return;
      const sessList = sRes.data || [];
      setSessions(sessList);
      if (sessList.length > 0) {
        const current = activeIdRef.current;
        if (!current || !sessList.some((s) => s.id === current)) {
          selectSession(sessList[0].id);
        }
      }
      const provList = pRes.data || [];
      setProviders(provList);
      if (provList.length > 0) {
        setProviderId((prev) => prev || (provList.find((p) => p.is_default) || provList[0]).id);
      }
      setTools(rRes.data?.tools || []);
      setAgents(aRes.data || []);
    })();
    return () => {
      cancelled = true;
    };
  }, [selectSession]);

  const loadEvents = useCallback(async (sid: string) => {
    if (!sid) {
      setMessages([]);
      return;
    }
    // 请求序号防乱序覆盖（只采纳最新一次请求的响应）
    const reqSeq = ++loadSeqRef.current;
    const res = await apiClient.request<
      Array<{ seq: number; event_type: string; payload: Record<string, unknown> }>
    >(`/ai-api/api/v1/ai/sessions/${sid}/events`, { silentError: true });

    // 若已切走会话、或有更新请求、或当前正在流式输出，丢弃过期快照，严禁覆盖用户正在看的消息
    if (reqSeq !== loadSeqRef.current || activeIdRef.current !== sid || streamingRef.current) {
      return;
    }

    const bubbles: ChatBubble[] = [];
    let pendingToolSteps: ToolStep[] = [];
    let pendingOrchSteps: OrchestrationStep[] = [];
    let hasInFlight = false;

    const flushPendingAsAssistant = (fallbackContent: string, seqKey: string | number) => {
      if (pendingToolSteps.length > 0 || pendingOrchSteps.length > 0) {
        bubbles.push({
          id: `a-pending-${seqKey}`,
          role: 'assistant',
          content: fallbackContent,
          toolSteps: pendingToolSteps.length > 0 ? [...pendingToolSteps] : undefined,
          orchestrationSteps: pendingOrchSteps.length > 0 ? [...pendingOrchSteps] : undefined,
        });
        pendingToolSteps = [];
        pendingOrchSteps = [];
      }
    };

    for (const ev of res.data || []) {
      if (ev.event_type === 'USER_MESSAGE') {
        flushPendingAsAssistant('', `before-${ev.seq}`);
        bubbles.push({ id: `u-${ev.seq}`, role: 'user', content: String(ev.payload.content || '') });
      } else if (ev.event_type === 'TOOL_RESULT') {
        pendingToolSteps.push({
          id: `t-${ev.seq}`,
          tool: String(ev.payload.tool || ''),
          status: String(ev.payload.status || 'COMPLETED'),
          error:
            ev.payload.output && typeof ev.payload.output === 'object'
              ? String((ev.payload.output as Record<string, unknown>).error || '') || undefined
              : undefined,
        });
      } else if (ev.event_type === 'ORCHESTRATION_DECISION') {
        const round = Number(ev.payload.round || 1);
        const action = String(ev.payload.action || 'finish');
        pendingOrchSteps.push({
          id: `dec-${ev.seq}`,
          kind: 'decision',
          round,
          label: action === 'delegate' ? `第 ${round} 轮 · 主 Agent 拆解并委派` : `第 ${round} 轮 · 主 Agent 评估收尾`,
          status: action === 'delegate' ? 'COMPLETED' : 'COMPLETED',
          detail: String(ev.payload.thought || ''),
        });
      } else if (ev.event_type === 'SUBAGENT_END') {
        const round = Number(ev.payload.round || 1);
        pendingOrchSteps.push({
          id: `sub-${ev.seq}`,
          kind: 'subagent',
          round,
          label: String(ev.payload.agent_id || ''),
          status: String(ev.payload.status || 'COMPLETED'),
          detail: String(ev.payload.error || ''),
        });
      } else if (ev.event_type === 'ASSISTANT_MESSAGE') {
        bubbles.push({
          id: `a-${ev.seq}`,
          role: 'assistant',
          content: String(ev.payload.content || ''),
          toolSteps: pendingToolSteps.length > 0 ? [...pendingToolSteps] : undefined,
          orchestrationSteps: pendingOrchSteps.length > 0 ? [...pendingOrchSteps] : undefined,
          charts: Array.isArray(ev.payload.charts) ? (ev.payload.charts as ChartSpec[]) : undefined,
          citations: (ev.payload.citations as ChatBubble['citations']) || [],
        });
        pendingToolSteps = [];
        pendingOrchSteps = [];
      } else if (ev.event_type === 'IN_FLIGHT_ASSISTANT') {
        const steps = Array.isArray(ev.payload.tool_steps)
          ? (ev.payload.tool_steps as ToolStep[])
          : undefined;
        bubbles.push({
          id: `inflight-${ev.seq}`,
          role: 'assistant',
          content: String(ev.payload.content || ''),
          thinking: ev.payload.thinking ? String(ev.payload.thinking) : undefined,
          toolSteps: steps && steps.length > 0 ? steps : undefined,
          charts: Array.isArray(ev.payload.charts) ? (ev.payload.charts as ChartSpec[]) : undefined,
          meta: '正在后台生成中…（刷新不中断）',
        });
        pendingToolSteps = [];
        pendingOrchSteps = [];
        hasInFlight = true;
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
    if (!hasInFlight) {
      flushPendingAsAssistant('（本轮执行已中断，以上为已完成的步骤记录）', 'tail');
    }
    setMessages(bubbles);
    // 若后端仍在后台生成，1.5s 后自动继续同步，直到完整落库
    if (hasInFlight) {
      window.setTimeout(() => {
        if (activeIdRef.current === sid && !streamingRef.current) {
          void loadEvents(sid);
        }
      }, 1500);
    }
  }, []);

  useEffect(() => {
    if (!activeId) return;
    if (skipLoadForSessionRef.current === activeId) {
      skipLoadForSessionRef.current = null;
      return;
    }
    void loadEvents(activeId);
  }, [activeId, loadEvents]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages]);

  const handleCreateSession = async (skipLoad = false): Promise<string | null> => {
    const res = await apiClient.request<SessionItem>('/ai-api/api/v1/ai/sessions', {
      method: 'POST',
      body: {
        title: input.trim().slice(0, 20) || '新对话',
        provider_id: providerId || null,
        enable_rag: enableRag,
        // 不再在对话框手动勾选工具，传 null 由 AI 根据权限与工具中心配置自主决策调用
        enabled_tools: null,
      },
    });
    if (skipLoad) {
      skipLoadForSessionRef.current = res.data.id;
    }
    setSessions((prev) => [res.data, ...prev]);
    selectSession(res.data.id);
    if (!skipLoad) setMessages([]);
    return res.data.id;
  };

  const handleImagePick = async (files: FileList | null) => {
    if (!files || files.length === 0) return;
    const loaded: string[] = [];
    for (const file of Array.from(files).slice(0, 4)) {
      if (!file.type.startsWith('image/')) continue;
      const dataUrl = await new Promise<string>((resolve) => {
        const reader = new FileReader();
        reader.onload = () => resolve(String(reader.result || ''));
        reader.readAsDataURL(file);
      });
      if (dataUrl) loaded.push(dataUrl);
    }
    setPendingImages((prev) => [...prev, ...loaded].slice(0, 4));
  };

  const handleSend = async () => {
    const text = input.trim();
    if ((!text && pendingImages.length === 0) || streaming) return;
    if (providers.length === 0) {
      toast.error('请先在「模型渠道」中配置至少一个模型接口');
      return;
    }

    let sid = activeId;
    if (!sid) {
      // 标记 skipLoad，防止刚建会话触发 useEffect 拉取空数组把用户刚发的消息冲掉！
      const created = await handleCreateSession(true);
      if (!created) return;
      sid = created;
    }

    const imagesToSend = [...pendingImages];
    const effectiveAgentId = mentionAgentId || selectedAgentId || null;
    setInput('');
    setPendingImages([]);
    setMentionAgentId('');
    setShowMentionMenu(false);

    const assistantId = `stream-${Date.now()}`;
    streamingRef.current = true;
    setMessages((prev) => [
      ...prev,
      { id: `u-${Date.now()}`, role: 'user', content: text || '（发送了图片）', images: imagesToSend },
      { id: assistantId, role: 'assistant', content: '', thinking: '', toolSteps: [] },
    ]);
    setStreaming(true);

    try {
      const ctx = apiClient.getContext();
      const headers: Record<string, string> = { 'Content-Type': 'application/json' };
      if (ctx.accessToken) headers.Authorization = `Bearer ${ctx.accessToken}`;
      if (ctx.tenantId) headers['X-Tenant-Id'] = ctx.tenantId;

      const endpoint = multiAgentMode
        ? '/ai-api/api/v1/ai/orchestrate'
        : `/ai-api/api/v1/ai/sessions/${sid}/chat`;
      const payload = multiAgentMode
        ? {
            session_id: sid,
            message: text || '请分析并协调子任务完成当前请求',
            provider_id: providerId || null,
            enable_thinking: enableThinking,
            enabled_tools: null,
            max_rounds: 3,
            max_parallel_subagents: 3,
          }
        : {
            message: text || '请描述并分析这张图片',
            provider_id: providerId || null,
            agent_id: effectiveAgentId,
            enable_rag: enableRag,
            enable_thinking: enableThinking,
            enabled_tools: null,
            images: imagesToSend,
          };

      const resp = await window.fetch(endpoint, {
        method: 'POST',
        headers,
        body: JSON.stringify(payload),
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
      // 帧级节流合并（rAF）：将高频 token/reasoning delta 合并为最多 60fps 一次 React 更新，避免全量消息 diff 卡顿
      let pendingContentDelta = '';
      let pendingThinkingDelta = '';
      let rafId: number | null = null;
      const flushDeltas = () => {
        if (rafId !== null) {
          window.cancelAnimationFrame(rafId);
          rafId = null;
        }
        if (!pendingContentDelta && !pendingThinkingDelta) return;
        const cDelta = pendingContentDelta;
        const tDelta = pendingThinkingDelta;
        pendingContentDelta = '';
        pendingThinkingDelta = '';
        setMessages((prev) =>
          prev.map((m) =>
            m.id === assistantId
              ? {
                  ...m,
                  content: cDelta ? m.content + cDelta : m.content,
                  thinking: tDelta ? (m.thinking || '') + tDelta : m.thinking,
                }
              : m
          )
        );
      };
      const scheduleFlush = () => {
        if (rafId === null) {
          rafId = window.requestAnimationFrame(flushDeltas);
        }
      };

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
              if (currentEvent === 'reasoning' && data.delta) {
                pendingThinkingDelta += String(data.delta);
                scheduleFlush();
              } else if (currentEvent === 'token' && data.delta) {
                pendingContentDelta += String(data.delta);
                scheduleFlush();
              } else if (currentEvent === 'tool_start') {
                flushDeltas();
                const callId = String(data.call_id || Date.now());
                const toolName = String(data.tool || '');
                setMessages((prev) =>
                  prev.map((m) =>
                    m.id === assistantId
                      ? {
                          ...m,
                          toolSteps: [...(m.toolSteps || []), { id: callId, tool: toolName, status: 'RUNNING' }],
                        }
                      : m
                  )
                );
              } else if (currentEvent === 'tool_result') {
                flushDeltas();
                const callId = String(data.call_id || '');
                const toolName = String(data.tool || '');
                const st = String(data.status || 'COMPLETED');
                const err = data.error ? String(data.error) : undefined;
                setMessages((prev) =>
                  prev.map((m) => {
                    if (m.id !== assistantId) return m;
                    const steps = [...(m.toolSteps || [])];
                    let idx = callId ? steps.findIndex((s) => s.id === callId) : -1;
                    if (idx < 0) {
                      for (let i = steps.length - 1; i >= 0; i -= 1) {
                        if (steps[i].tool === toolName && steps[i].status === 'RUNNING') {
                          idx = i;
                          break;
                        }
                      }
                    }
                    if (idx >= 0) steps[idx] = { ...steps[idx], status: st, error: err };
                    else steps.push({ id: callId || `${Date.now()}`, tool: toolName, status: st, error: err });
                    return { ...m, toolSteps: steps };
                  })
                );
              } else if (currentEvent === 'hitl_paused') {
                flushDeltas();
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
              } else if (currentEvent === 'orchestration_decision') {
                const round = Number(data.round || 1);
                const action = String(data.action || 'finish');
                const thought = String(data.thought || '');
                setMessages((prev) =>
                  prev.map((m) =>
                    m.id === assistantId
                      ? {
                          ...m,
                          orchestrationSteps: [
                            ...(m.orchestrationSteps || []),
                            {
                              id: `dec-${round}-${Date.now()}`,
                              kind: 'decision',
                              round,
                              label: action === 'delegate' ? `第 ${round} 轮 · 主 Agent 拆解并委派` : `第 ${round} 轮 · 主 Agent 评估收尾`,
                              status: action === 'delegate' ? 'RUNNING' : 'COMPLETED',
                              detail: thought,
                            },
                          ],
                        }
                      : m
                  )
                );
              } else if (currentEvent === 'chart' && data.xAxis && data.series) {
                const spec = data as unknown as ChartSpec;
                setMessages((prev) =>
                  prev.map((m) =>
                    m.id === assistantId
                      ? { ...m, charts: [...(m.charts || []), spec] }
                      : m
                  )
                );
              } else if (currentEvent === 'subagent_start') {
                const round = Number(data.round || 1);
                const aid = String(data.agent_id || '');
                const aname = String(data.agent_name || aid);
                const isDyn = Boolean(data.is_dynamic);
                const role = data.role ? String(data.role) : undefined;
                const allowedTools = Array.isArray(data.allowed_tools)
                  ? (data.allowed_tools as string[])
                  : [];
                setMessages((prev) =>
                  prev.map((m) =>
                    m.id === assistantId
                      ? {
                          ...m,
                          orchestrationSteps: [
                            ...(m.orchestrationSteps || []),
                            {
                              id: `sub-${round}-${aid}`,
                              kind: 'subagent',
                              round,
                              label: aname,
                              status: 'RUNNING',
                              isDynamic: isDyn,
                              role,
                              allowedTools,
                              detail: String(data.task || ''),
                            },
                          ],
                        }
                      : m
                  )
                );
              } else if (currentEvent === 'subagent_done') {
                const round = Number(data.round || 1);
                const aid = String(data.agent_id || '');
                const st = String(data.status || 'COMPLETED');
                const tokensUsed = Number(data.tokens_used || 0);
                const stepsUsed = Number(data.steps_used || 0);
                setMessages((prev) =>
                  prev.map((m) => {
                    if (m.id !== assistantId) return m;
                    const list = [...(m.orchestrationSteps || [])];
                    const idx = list.findIndex((s) => s.id === `sub-${round}-${aid}`);
                    const preview = String(data.summary_preview || data.error || '');
                    if (idx >= 0) {
                      list[idx] = {
                        ...list[idx],
                        status: st,
                        tokensUsed,
                        stepsUsed,
                        detail: preview || list[idx].detail,
                      };
                    }
                    return { ...m, orchestrationSteps: list };
                  })
                );
              } else if (currentEvent === 'done') {
                flushDeltas();
                const cites = (data.citations as ChatBubble['citations']) || [];
                const isMulti = data.mode === 'multi_agent_orchestration';
                setMessages((prev) =>
                  prev.map((m) =>
                    m.id === assistantId
                      ? {
                          ...m,
                          citations: cites,
                          meta: isMulti
                            ? `编排完成 · 子 Agent ${String(data.subagent_count || 0)} 个（新建 ${String(data.spawned_count || 0)}）· 消耗 ${String(data.total_tokens || 0)} Token`
                            : `执行 ${String(data.steps || 1)} 步 · 消耗 ${String(data.total_tokens || 0)} Token`,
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
      // 流结束后强制 flush 剩余未绘制的 delta，避免末尾几个字丢失
      flushDeltas();
      // 静默同步最新 Token 计数与会话排序，不破坏当前消息列表
      void refreshSessions();
    } finally {
      streamingRef.current = false;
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
        <div className="mt-3 max-h-[540px] space-y-1.5 overflow-y-auto">
          {sessions.length === 0 ? (
            <div className="py-10 text-center text-xs text-slate-400">暂无会话，直接提问即可开始</div>
          ) : (
            sessions.map((s) => (
              <button
                key={s.id}
                type="button"
                onClick={() => selectSession(s.id)}
                className={`w-full rounded-md px-2.5 py-2 text-left text-xs transition ${
                  activeId === s.id
                    ? 'bg-blue-50 font-medium text-[#1677ff]'
                    : 'text-slate-700 hover:bg-slate-50'
                }`}
              >
                <div className="truncate">{s.title}</div>
                <div className="mt-0.5 text-[10px] text-slate-400">累计 {s.total_tokens} Token</div>
              </button>
            ))
          )}
        </div>
      </div>

      {/* 右侧流式对话区 */}
      <div className="ant-card flex min-h-[580px] flex-col p-4 lg:col-span-9">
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
                  {p.name}
                </option>
              ))
            )}
          </select>

          <select
            className={`ant-input w-44 text-xs ${
              selectedAgentId && !multiAgentMode ? 'border-[#1677ff] bg-blue-50/40 font-medium text-[#1677ff]' : ''
            }`}
            value={multiAgentMode ? '' : selectedAgentId}
            disabled={multiAgentMode}
            onChange={(e) => setSelectedAgentId(e.target.value)}
            title={
              multiAgentMode
                ? '主从多智能体编排模式下由主控 Agent 自动调度所有专家'
                : '可指定具体专家 Agent 专职作答，也可不选（使用通用智能助手）'
            }
          >
            <option value="">{multiAgentMode ? '自动调度所有专家' : '通用智能助手（不指定专家）'}</option>
            {agents.map((a) => (
              <option key={a.id} value={a.id}>
                专家：{a.name}
              </option>
            ))}
          </select>

          <button
            type="button"
            onClick={() => setEnableThinking((v) => !v)}
            className={`inline-flex items-center gap-1 rounded border px-2 py-1 text-[11px] transition ${
              enableThinking
                ? 'border-purple-300 bg-purple-50 text-purple-700'
                : 'border-emerald-300 bg-emerald-50 text-emerald-700'
            }`}
            title="快速模式跳过推理模型的长思考链，首字响应显著提速"
          >
            {enableThinking ? <Brain className="h-3 w-3" /> : <Zap className="h-3 w-3" />}
            {enableThinking ? '深度思考' : '快速模式'}
          </button>

          <button
            type="button"
            onClick={() => setMultiAgentMode((v) => !v)}
            className={`inline-flex items-center gap-1 rounded border px-2 py-1 text-[11px] font-medium transition ${
              multiAgentMode
                ? 'border-purple-500 bg-purple-50 text-purple-700'
                : 'border-slate-200 text-slate-600 hover:bg-slate-50'
            }`}
            title="开启后由主 Agent 分析任务，委派或动态新建子 Agent 并行执行，再汇总评估是否继续"
          >
            <Bot className="h-3 w-3" />
            {multiAgentMode ? '主从编排：开' : '单 Agent'}
          </button>

          <label className="inline-flex cursor-pointer items-center gap-1 rounded border border-slate-200 px-2 py-1 text-[11px] text-slate-700">
            <input
              type="checkbox"
              checked={enableRag}
              onChange={(e) => setEnableRag(e.target.checked)}
            />
            <BookOpen className="h-3 w-3 text-[#1677ff]" />
            知识库
          </label>

          <span
            className="inline-flex items-center gap-1 rounded border border-slate-200 bg-slate-50 px-2 py-1 text-[11px] text-slate-600"
            title={
              tools.length > 0
                ? `已挂载工具（由 AI 自动决定是否调用，高危工具需人工审批）：${tools.map((t) => t.name).join('、')}`
                : '当前暂无已挂载工具，可在「Skill 与 MCP」中配置'
            }
          >
            <Wrench className="h-3 w-3 text-[#1677ff]" />
            AI 自动调用工具（{tools.length}）
          </span>
        </div>

        {/* 选中具体专家时的身份提示横幅 */}
        {!multiAgentMode && selectedAgentId && (() => {
          const activeExpert = agents.find((a) => a.id === selectedAgentId);
          if (!activeExpert) return null;
          return (
            <div className="mt-2 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-blue-200 bg-blue-50/60 px-3 py-2 text-[11px]">
              <div className="flex flex-wrap items-center gap-2">
                <span className="inline-flex items-center gap-1 font-semibold text-[#1677ff]">
                  <Bot className="h-3.5 w-3.5" />
                  当前专家：{activeExpert.name}
                </span>
                <span className="text-slate-600">{activeExpert.role}</span>
                {activeExpert.allowed_tools.length > 0 && (
                  <span className="flex flex-wrap gap-1">
                    {activeExpert.allowed_tools.map((tn) => (
                      <span key={tn} className="rounded bg-white px-1.5 py-0.5 font-mono text-[10px] text-slate-600">
                        {tn}
                      </span>
                    ))}
                  </span>
                )}
              </div>
              <button
                type="button"
                onClick={() => setSelectedAgentId('')}
                className="shrink-0 rounded border border-blue-200 bg-white px-2 py-0.5 text-[10px] text-[#1677ff] hover:bg-blue-100/50"
              >
                切回通用助手
              </button>
            </div>
          );
        })()}

        {/* 消息流（按：用户消息 → 思考/工具步骤 → Markdown 最终回答 → 引用角标 顺序整齐渲染） */}
        <div className="flex-1 space-y-3 overflow-y-auto py-4 text-xs">
          {messages.length === 0 ? (
            <div className="flex h-full flex-col items-center justify-center gap-4 px-4 py-6">
              <div className="text-center">
                <Bot className="mx-auto mb-2 h-8 w-8 text-[#1677ff]/70" />
                <div className="text-sm font-semibold text-slate-800">
                  {!multiAgentMode && selectedAgentId
                    ? agents.find((a) => a.id === selectedAgentId)?.name || selectedAgentId
                    : 'Tian-Admin 智能助手'}
                </div>
                <p className="mt-1 max-w-lg text-xs text-slate-500">
                  {!multiAgentMode && selectedAgentId
                    ? agents.find((a) => a.id === selectedAgentId)?.opener ||
                      agents.find((a) => a.id === selectedAgentId)?.welcome_message ||
                      '已锁定专职专家，请直接提问'
                    : '不选专家时由主 Agent 自动发现并按需下发给已发布专家；也可直接点击下方专家卡片，或在输入框打 @ 单次唤起'}
                </p>
              </div>
              {!multiAgentMode && !selectedAgentId && agents.length > 0 && (
                <div className="grid w-full max-w-2xl grid-cols-1 gap-2 sm:grid-cols-3">
                  {agents.slice(0, 6).map((a) => (
                    <button
                      key={a.id}
                      type="button"
                      onClick={() => setSelectedAgentId(a.id)}
                      className="rounded-lg border border-slate-200 bg-slate-50/60 p-2.5 text-left transition hover:border-[#1677ff] hover:bg-blue-50/40"
                    >
                      <div className="flex items-center gap-1.5 font-semibold text-slate-800">
                        <span className="inline-flex h-5 w-5 items-center justify-center rounded bg-[#1677ff] text-[10px] text-white">
                          {a.avatar || a.name.slice(0, 1)}
                        </span>
                        <span className="truncate">{a.name}</span>
                      </div>
                      <div className="mt-1 line-clamp-2 text-[11px] text-slate-500">{a.role}</div>
                    </button>
                  ))}
                </div>
              )}
              {!multiAgentMode && selectedAgentId && (() => {
                const stList = agents.find((a) => a.id === selectedAgentId)?.starters || [];
                if (stList.length === 0) return null;
                return (
                  <div className="flex flex-wrap justify-center gap-1.5">
                    {stList.map((st, idx) => (
                      <button
                        key={idx}
                        type="button"
                        onClick={() => setInput(st)}
                        className="rounded-full border border-blue-200 bg-blue-50/50 px-3 py-1 text-[11px] text-[#1677ff] hover:bg-blue-100/60"
                      >
                        {st}
                      </button>
                    ))}
                  </div>
                );
              })()}
            </div>
          ) : (
            messages.map((m) => {
              if (m.role === 'hitl') {
                const st = STATUS_ZH[m.status || 'PENDING'] || { label: m.status || '待处理', tone: 'orange' as const };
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
                      <StatusTag tone={st.tone}>{st.label}</StatusTag>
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
                    className={`max-w-[85%] rounded-xl px-3.5 py-2.5 ${
                      m.role === 'user'
                        ? 'bg-[#1677ff] text-white'
                        : 'border border-slate-200 bg-white text-slate-800'
                    }`}
                  >
                    {/* 用户上传的图片缩略图 */}
                    {m.images && m.images.length > 0 && (
                      <div className="mb-2 flex flex-wrap gap-2">
                        {m.images.map((src, i) => (
                          <img
                            key={i}
                            src={src}
                            alt="上传图片"
                            className="h-20 w-20 rounded-md border border-white/30 object-cover"
                          />
                        ))}
                      </div>
                    )}

                    {/* Gemini 风格主从多智能体实时协作时间线 */}
                    {m.role === 'assistant' && m.orchestrationSteps && m.orchestrationSteps.length > 0 && (
                      <details
                        open
                        className="mb-2.5 overflow-hidden rounded-xl border border-purple-200 bg-gradient-to-b from-purple-50/70 to-white text-[11px] shadow-sm"
                      >
                        <summary className="flex cursor-pointer items-center justify-between px-3 py-2 font-semibold text-purple-900">
                          <span className="inline-flex items-center gap-1.5">
                            <Bot className="h-3.5 w-3.5 text-purple-600" />
                            多智能体协作轨迹（{m.orchestrationSteps.filter((s) => s.kind === 'subagent').length} 个子 Agent）
                          </span>
                          <span className="font-mono text-[10px] font-normal text-purple-600">
                            {m.orchestrationSteps.some((s) => s.status === 'RUNNING') ? '协作执行中…' : '协作已完成'}
                          </span>
                        </summary>
                        <div className="space-y-2 border-t border-purple-100 px-3 py-2.5">
                          {m.orchestrationSteps.map((st) => {
                            const tag = STATUS_ZH[st.status] || { label: st.status, tone: 'default' as const };
                            const isRunning = st.status === 'RUNNING';
                            return (
                              <div
                                key={st.id}
                                className={`rounded-lg border p-2.5 transition ${
                                  st.kind === 'decision'
                                    ? 'border-blue-100 bg-blue-50/50'
                                    : 'border-slate-200 bg-white'
                                }`}
                              >
                                <div className="flex flex-wrap items-center justify-between gap-1.5">
                                  <span className="inline-flex items-center gap-1.5 font-semibold text-slate-900">
                                    <span
                                      className={`h-2 w-2 rounded-full ${
                                        isRunning
                                          ? 'animate-pulse bg-[#1677ff]'
                                          : st.status === 'COMPLETED'
                                            ? 'bg-emerald-500'
                                            : 'bg-rose-500'
                                      }`}
                                    />
                                    {st.kind === 'decision' ? `主控 · ${st.label}` : st.label}
                                    {st.isDynamic && (
                                      <span className="rounded bg-purple-100 px-1.5 py-0.5 text-[10px] font-medium text-purple-700">
                                        动态新建
                                      </span>
                                    )}
                                  </span>
                                  <div className="flex items-center gap-1.5">
                                    {st.tokensUsed ? (
                                      <span className="font-mono text-[10px] text-slate-400">
                                        {st.stepsUsed || 1}步 · {st.tokensUsed} tok
                                      </span>
                                    ) : null}
                                    <StatusTag tone={tag.tone}>{tag.label}</StatusTag>
                                  </div>
                                </div>
                                {st.role && (
                                  <div className="mt-1 text-[10px] text-slate-500">职责：{st.role}</div>
                                )}
                                {st.allowedTools && st.allowedTools.length > 0 && (
                                  <div className="mt-1 flex flex-wrap gap-1">
                                    {st.allowedTools.map((tn) => (
                                      <span key={tn} className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-[10px] text-slate-600">
                                        {tn}
                                      </span>
                                    ))}
                                  </div>
                                )}
                                {st.detail && (
                                  <div className="mt-1.5 whitespace-pre-wrap rounded bg-slate-50 px-2 py-1 text-[11px] leading-relaxed text-slate-600">
                                    {st.detail}
                                  </div>
                                )}
                              </div>
                            );
                          })}
                        </div>
                      </details>
                    )}

                    {/* 确定性实时数据趋势图（直接由工具真实时序数据渲染，100% 零幻觉） */}
                    {m.role === 'assistant' && m.charts && m.charts.length > 0 && (
                      <div className="mb-2 space-y-2">
                        {m.charts.map((spec, ci) => (
                          <AiChartBlock key={ci} spec={spec} />
                        ))}
                      </div>
                    )}

                    {/* 思考过程折叠区 */}
                    {m.role === 'assistant' && m.thinking && (
                      <details className="mb-2 rounded border border-slate-200 bg-slate-50 px-2.5 py-1.5 text-[11px] text-slate-500">
                        <summary className="cursor-pointer font-medium text-slate-600">
                          查看思考过程（{m.thinking.length} 字）
                        </summary>
                        <div className="mt-1 whitespace-pre-wrap leading-relaxed">{m.thinking}</div>
                      </details>
                    )}

                    {/* 工具执行步骤（整齐置顶于最终回答之上） */}
                    {m.role === 'assistant' && m.toolSteps && m.toolSteps.length > 0 && (
                      <div className="mb-2 flex flex-col gap-1 border-b border-slate-100 pb-2">
                        {m.toolSteps.map((step) => {
                          const st = STATUS_ZH[step.status] || { label: step.status, tone: 'default' as const };
                          return (
                            <div
                              key={step.id}
                              className="flex flex-wrap items-center gap-1.5 text-[11px] text-slate-600"
                            >
                              <Wrench className="h-3 w-3 text-slate-400" />
                              <span className="font-mono">{step.tool}</span>
                              <StatusTag tone={st.tone}>{st.label}</StatusTag>
                              {step.error && <span className="truncate text-rose-500">{step.error}</span>}
                            </div>
                          );
                        })}
                      </div>
                    )}

                    {/* 正文：用户纯文本 / 助手安全 Markdown 渲染 */}
                    {m.role === 'user' ? (
                      <div className="whitespace-pre-wrap text-xs leading-relaxed">{m.content}</div>
                    ) : m.content ? (
                      <MarkdownView content={m.content} />
                    ) : (
                      <div className="text-xs text-slate-400">{streaming ? '正在生成回复...' : ''}</div>
                    )}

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

        {/* 待发送图片预览条 */}
        {pendingImages.length > 0 && (
          <div className="mb-2 flex flex-wrap gap-2 border-t border-slate-100 pt-2">
            {pendingImages.map((src, idx) => (
              <div key={idx} className="relative">
                <img src={src} alt="预览" className="h-14 w-14 rounded-md border border-slate-200 object-cover" />
                <button
                  type="button"
                  onClick={() => setPendingImages((prev) => prev.filter((_, i) => i !== idx))}
                  className="absolute -top-1.5 -right-1.5 flex h-4 w-4 items-center justify-center rounded-full bg-slate-800 text-[10px] text-white"
                >
                  ×
                </button>
              </div>
            ))}
          </div>
        )}

        {/* 底部输入栏（支持 @ 实时联想单次唤起已发布专家） */}
        <div className="relative border-t border-slate-100 pt-3">
          {showMentionMenu && !multiAgentMode && agents.length > 0 && (
            <div className="absolute bottom-full left-10 z-20 mb-2 w-72 rounded-xl border border-slate-200 bg-white p-1.5 shadow-lg">
              <div className="px-2 py-1 text-[10px] font-semibold text-slate-400">
                单次 @ 唤起已发布专家（不切换整场会话）
              </div>
              {agents.map((a) => (
                <button
                  key={a.id}
                  type="button"
                  onClick={() => {
                    setMentionAgentId(a.id);
                    setInput((prev) => prev.replace(/@$/, `@${a.name} `));
                    setShowMentionMenu(false);
                  }}
                  className="flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left text-xs hover:bg-blue-50"
                >
                  <span className="inline-flex h-6 w-6 shrink-0 items-center justify-center rounded bg-[#1677ff] text-[10px] font-bold text-white">
                    {a.avatar || a.name.slice(0, 1)}
                  </span>
                  <div className="min-w-0">
                    <div className="font-medium text-slate-800">{a.name}</div>
                    <div className="truncate text-[10px] text-slate-400">{a.role}</div>
                  </div>
                </button>
              ))}
            </div>
          )}

          {mentionAgentId && (
            <div className="mb-1.5 flex items-center gap-2 text-[11px]">
              <span className="inline-flex items-center gap-1 rounded-full bg-blue-50 px-2.5 py-0.5 font-medium text-[#1677ff]">
                本条已 @ 唤起：{agents.find((a) => a.id === mentionAgentId)?.name || mentionAgentId}
                <button
                  type="button"
                  onClick={() => setMentionAgentId('')}
                  className="ml-1 text-slate-400 hover:text-slate-700"
                >
                  ×
                </button>
              </span>
            </div>
          )}

          <div className="flex items-end gap-2">
            <label
              title="上传图片（支持多模态视觉模型分析）"
              className="flex h-9 w-9 shrink-0 cursor-pointer items-center justify-center rounded-md border border-slate-200 bg-slate-50 text-slate-600 hover:border-blue-300 hover:bg-blue-50 hover:text-[#1677ff]"
            >
              <ImagePlus className="h-4 w-4" />
              <input
                type="file"
                accept="image/*"
                multiple
                className="hidden"
                onChange={(e) => void handleImagePick(e.target.files)}
              />
            </label>
            <textarea
              rows={2}
              className="ant-input flex-1 text-xs"
              placeholder="输入问题，或输入 @ 临时唤起某位专家（Ctrl+Enter 发送）"
              value={input}
              onChange={(e) => {
                const v = e.target.value;
                setInput(v);
                setShowMentionMenu(v.endsWith('@') && !multiAgentMode);
              }}
              onKeyDown={(e) => {
                if (e.key === 'Escape') setShowMentionMenu(false);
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
    </div>
  );
};
