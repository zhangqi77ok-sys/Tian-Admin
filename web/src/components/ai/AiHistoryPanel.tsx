import React, { useCallback, useEffect, useState } from 'react';
import { ChevronLeft, ChevronRight, Eye, MessageSquare, Search } from 'lucide-react';
import { ModalDialog } from '../ModalDialog';
import { Button } from '../ui/Button';
import { StatusTag } from '../ui/StatusTag';
import { apiClient } from '../../lib/apiClient';
import { MarkdownView } from './MarkdownView';

interface AdminSessionItem {
  id: string;
  title: string;
  user_id: string;
  provider_id?: string | null;
  enable_rag: boolean;
  total_tokens: number;
  is_running?: boolean;
  updated_at: number;
}

interface AdminSessionPage {
  total: number;
  page: number;
  page_size: number;
  items: AdminSessionItem[];
}

interface AuditEvent {
  seq: number;
  event_type: string;
  payload: Record<string, unknown>;
  tokens: number;
  trace_id: string;
  created_at: string;
}

const EV_ZH: Record<string, { label: string; tone: 'blue' | 'green' | 'orange' | 'purple' | 'default' }> = {
  USER_MESSAGE: { label: '用户提问', tone: 'blue' },
  ASSISTANT_MESSAGE: { label: 'AI 回复', tone: 'green' },
  TOOL_CALL: { label: '调用工具', tone: 'purple' },
  TOOL_RESULT: { label: '工具返回', tone: 'default' },
  ORCHESTRATION_DECISION: { label: '主控决策', tone: 'purple' },
  SUBAGENT_START: { label: '子 Agent 启动', tone: 'blue' },
  SUBAGENT_END: { label: '子 Agent 结束', tone: 'green' },
  HITL_PAUSED: { label: '人工审批挂起', tone: 'orange' },
};

export const AiHistoryPanel: React.FC = () => {
  const [data, setData] = useState<AdminSessionPage>({ total: 0, page: 1, page_size: 15, items: [] });
  const [page, setPage] = useState(1);
  const [keyword, setKeyword] = useState('');
  const [queryKw, setQueryKw] = useState('');
  const [loading, setLoading] = useState(false);

  const [detailOpen, setDetailOpen] = useState(false);
  const [detailTitle, setDetailTitle] = useState('');
  const [detailEvents, setDetailEvents] = useState<AuditEvent[]>([]);

  const loadSessions = useCallback(async (p: number, kw: string) => {
    setLoading(true);
    try {
      const params = new URLSearchParams({ page: String(p), page_size: '15' });
      if (kw.trim()) params.set('keyword', kw.trim());
      const res = await apiClient.request<AdminSessionPage>(
        `/ai-api/api/v1/ai/admin/sessions?${params.toString()}`
      );
      setData(res.data || { total: 0, page: p, page_size: 15, items: [] });
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadSessions(page, queryKw);
  }, [page, queryKw, loadSessions]);

  const openDetail = async (item: AdminSessionItem) => {
    setDetailTitle(item.title);
    setDetailOpen(true);
    setDetailEvents([]);
    const res = await apiClient.request<AuditEvent[]>(
      `/ai-api/api/v1/ai/admin/sessions/${item.id}/events`
    );
    setDetailEvents(res.data || []);
  };

  const totalPages = Math.max(1, Math.ceil(data.total / (data.page_size || 15)));

  return (
    <div className="ant-card overflow-hidden">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 px-4 py-3">
        <div>
          <div className="flex items-center gap-1.5 text-[13px] font-semibold text-slate-900">
            <MessageSquare className="h-4 w-4 text-[#1677ff]" />
            对话历史审计记录（共 {data.total} 条）
          </div>
          <div className="text-[11px] text-slate-400">
            按租户强隔离分页检索全部 AI 会话，支持下钻查看每轮提问、工具调用与 Token 消耗
          </div>
        </div>
        <div className="flex items-center gap-2">
          <input
            className="ant-input h-8 w-56 text-xs"
            placeholder="搜索标题 / 用户 ID / 会话 ID"
            value={keyword}
            onChange={(e) => setKeyword(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter') {
                setPage(1);
                setQueryKw(keyword);
              }
            }}
          />
          <Button
            size="sm"
            variant="primary"
            icon={<Search className="h-3.5 w-3.5" />}
            onClick={() => {
              setPage(1);
              setQueryKw(keyword);
            }}
          >
            查询
          </Button>
        </div>
      </div>

      <div className="table-wrapper">
        <table className="tian-table">
          <thead>
            <tr>
              <th>会话标题</th>
              <th>用户 ID</th>
              <th>状态</th>
              <th>累计 Token</th>
              <th>最近活跃</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            {loading ? (
              <tr>
                <td colSpan={6} className="py-10 text-center text-xs text-slate-400">
                  加载中…
                </td>
              </tr>
            ) : data.items.length === 0 ? (
              <tr>
                <td colSpan={6} className="py-10 text-center text-xs text-slate-400">
                  暂无历史对话记录
                </td>
              </tr>
            ) : (
              data.items.map((item) => (
                <tr key={item.id}>
                  <td className="max-w-[260px] truncate font-medium text-slate-900">{item.title}</td>
                  <td className="font-mono text-xs text-slate-500">{item.user_id}</td>
                  <td>
                    {item.is_running ? (
                      <StatusTag tone="blue" dot>
                        生成中
                      </StatusTag>
                    ) : (
                      <StatusTag tone="green">已完成</StatusTag>
                    )}
                  </td>
                  <td className="font-mono text-xs text-slate-700">{item.total_tokens}</td>
                  <td className="font-mono text-xs text-slate-500">
                    {item.updated_at ? new Date(item.updated_at * 1000).toLocaleString() : '-'}
                  </td>
                  <td>
                    <Button
                      size="sm"
                      icon={<Eye className="h-3 w-3" />}
                      onClick={() => void openDetail(item)}
                    >
                      查看明细
                    </Button>
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>

      {/* 分页条 */}
      <div className="flex items-center justify-between border-t border-slate-100 px-4 py-2.5 text-xs text-slate-500">
        <span>
          第 {page} / {totalPages} 页 · 共 {data.total} 条
        </span>
        <div className="flex gap-1.5">
          <Button
            size="sm"
            disabled={page <= 1}
            icon={<ChevronLeft className="h-3.5 w-3.5" />}
            onClick={() => setPage((p) => Math.max(1, p - 1))}
          >
            上一页
          </Button>
          <Button
            size="sm"
            disabled={page >= totalPages}
            onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
          >
            下一页
            <ChevronRight className="ml-1 inline h-3.5 w-3.5" />
          </Button>
        </div>
      </div>

      {/* 会话完整事件明细弹窗 */}
      <ModalDialog open={detailOpen} onClose={() => setDetailOpen(false)} title={`会话明细：${detailTitle}`}>
        <div className="max-h-[65vh] space-y-2.5 overflow-y-auto pr-1 text-xs">
          {detailEvents.length === 0 ? (
            <div className="py-8 text-center text-slate-400">暂无事件记录</div>
          ) : (
            detailEvents.map((ev) => {
              const meta = EV_ZH[ev.event_type] || { label: ev.event_type, tone: 'default' as const };
              return (
                <div key={ev.seq} className="rounded-lg border border-slate-200 bg-slate-50/50 p-3">
                  <div className="mb-1.5 flex items-center justify-between gap-2">
                    <span className="inline-flex items-center gap-1.5">
                      <StatusTag tone={meta.tone}>{meta.label}</StatusTag>
                      <span className="font-mono text-[10px] text-slate-400">#{ev.seq}</span>
                    </span>
                    <span className="font-mono text-[10px] text-slate-400">
                      {ev.tokens > 0 ? `${ev.tokens} tok · ` : ''}
                      {ev.created_at ? ev.created_at.slice(0, 19).replace('T', ' ') : ''}
                    </span>
                  </div>
                  {ev.event_type === 'ASSISTANT_MESSAGE' || ev.event_type === 'USER_MESSAGE' ? (
                    <MarkdownView content={String(ev.payload.content || '')} />
                  ) : (
                    <pre className="max-h-40 overflow-auto rounded bg-white p-2 font-mono text-[11px] text-slate-700">
                      {JSON.stringify(ev.payload, null, 2)}
                    </pre>
                  )}
                </div>
              );
            })
          )}
        </div>
      </ModalDialog>
    </div>
  );
};
