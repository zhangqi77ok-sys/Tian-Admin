import React, { useCallback, useEffect, useState } from 'react';
import { Trash2, Upload } from 'lucide-react';
import { Button } from '../ui/Button';
import { StatusTag } from '../ui/StatusTag';
import { toast } from '../ui/Toast';
import { apiClient } from '../../lib/apiClient';

interface RagDocItem {
  doc_id: string;
  title: string;
  category: string;
  chunk_strategy?: string;
  tags?: string[];
  chunk_count: number;
}

const STRATEGY_ZH: Record<string, string> = {
  paragraph: '按段落',
  fixed: '固定窗口',
  parent_child: '父子分片',
};

export const AiKnowledgePanel: React.FC = () => {
  const [docs, setDocs] = useState<RagDocItem[]>([]);
  const [title, setTitle] = useState('');
  const [category, setCategory] = useState('SOP');
  const [strategy, setStrategy] = useState<'paragraph' | 'fixed' | 'parent_child'>('parent_child');
  const [chunkSize, setChunkSize] = useState('500');
  const [chunkOverlap, setChunkOverlap] = useState('80');
  const [tagsInput, setTagsInput] = useState('');
  const [content, setContent] = useState('');
  const [busy, setBusy] = useState<string | null>(null);

  const loadDocs = useCallback(async () => {
    const res = await apiClient.request<RagDocItem[]>('/ai-api/api/v1/ai/rag/documents');
    setDocs(res.data || []);
  }, []);

  useEffect(() => {
    void loadDocs();
  }, [loadDocs]);

  const handleIngest = async () => {
    if (!title.trim() || !content.trim()) {
      toast.error('请填写文档标题与正文内容');
      return;
    }
    const tags = tagsInput
      .split(/[,，\s]+/)
      .map((s) => s.trim())
      .filter(Boolean);
    setBusy('ingest');
    try {
      const res = await apiClient.request<{ chunk_count: number }>('/ai-api/api/v1/ai/rag/documents', {
        method: 'POST',
        body: {
          title: title.trim(),
          category,
          chunk_strategy: strategy,
          chunk_size: Number(chunkSize) || 500,
          chunk_overlap: Number(chunkOverlap) || 80,
          tags,
          content,
        },
      });
      setTitle('');
      setContent('');
      setTagsInput('');
      toast.success(`已按「${STRATEGY_ZH[strategy]}」切片入库（${res.data.chunk_count} 段）`);
      await loadDocs();
    } finally {
      setBusy(null);
    }
  };

  const handleFilePick = async (file: File | undefined) => {
    if (!file) return;
    const text = await file.text();
    if (!title.trim()) setTitle(file.name.replace(/\.(md|txt)$/i, ''));
    setContent(text);
    toast.info(`已读取 ${file.name}，选择分片方式后点击「切片入库」`);
  };

  const handleDelete = async (docId: string) => {
    setBusy(`del-${docId}`);
    try {
      await apiClient.request(`/ai-api/api/v1/ai/rag/documents/${docId}`, { method: 'DELETE' });
      toast.success('文档已删除');
      await loadDocs();
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
      <div className="ant-card space-y-3 p-5 text-xs lg:col-span-5">
        <div className="flex items-center justify-between">
          <span className="text-[13px] font-semibold text-slate-900">导入知识文档</span>
          <label className="inline-flex cursor-pointer items-center gap-1 rounded border border-slate-200 bg-slate-50 px-2.5 py-1 text-[11px] text-slate-700 hover:bg-blue-50 hover:text-[#1677ff]">
            <Upload className="h-3 w-3" />
            读取 .md / .txt
            <input
              type="file"
              accept=".md,.txt"
              className="hidden"
              onChange={(e) => void handleFilePick(e.target.files?.[0])}
            />
          </label>
        </div>

        <div className="grid grid-cols-3 gap-2">
          <input
            className="ant-input col-span-2"
            placeholder="文档标题（如：动火作业审批规范）"
            value={title}
            onChange={(e) => setTitle(e.target.value)}
          />
          <select className="ant-input" value={category} onChange={(e) => setCategory(e.target.value)}>
            <option value="SOP">SOP 规范</option>
            <option value="POLICY">规章制度</option>
            <option value="FAQ">常见问答</option>
            <option value="GENERAL">通用文档</option>
          </select>
        </div>

        {/* 分片方式与父子分片参数 */}
        <div className="space-y-2 rounded-md border border-slate-200 bg-slate-50/60 p-3">
          <div className="font-medium text-slate-700">分片策略</div>
          <select
            className="ant-input w-full"
            value={strategy}
            onChange={(e) => setStrategy(e.target.value as 'paragraph' | 'fixed' | 'parent_child')}
          >
            <option value="parent_child">父子分片（推荐：小块精准检索 + 返回完整父段）</option>
            <option value="paragraph">按段落自然切分（适合结构清晰的制度）</option>
            <option value="fixed">固定长度 + 重叠窗口（适合长篇纯文本）</option>
          </select>
          {strategy !== 'paragraph' && (
            <div className="grid grid-cols-2 gap-2">
              <label>
                <span className="mb-0.5 block text-[11px] text-slate-500">切片大小（字符）</span>
                <input
                  className="ant-input w-full font-mono"
                  value={chunkSize}
                  onChange={(e) => setChunkSize(e.target.value)}
                />
              </label>
              <label>
                <span className="mb-0.5 block text-[11px] text-slate-500">重叠窗口（字符）</span>
                <input
                  className="ant-input w-full font-mono"
                  value={chunkOverlap}
                  onChange={(e) => setChunkOverlap(e.target.value)}
                />
              </label>
            </div>
          )}
        </div>

        <label className="block">
          <span className="mb-1 block text-slate-600">文档标签（逗号或空格分隔）</span>
          <input
            className="ant-input w-full"
            placeholder="如：化工, 安全规范, 动火"
            value={tagsInput}
            onChange={(e) => setTagsInput(e.target.value)}
          />
        </label>

        <textarea
          rows={6}
          className="ant-input w-full"
          placeholder="粘贴规章制度正文，系统将严格按当前集团隔离存储..."
          value={content}
          onChange={(e) => setContent(e.target.value)}
        />
        <Button variant="primary" loading={busy === 'ingest'} onClick={() => void handleIngest()}>
          切片入库
        </Button>
      </div>

      <div className="ant-card overflow-hidden lg:col-span-7">
        <div className="border-b border-slate-100 px-4 py-3 text-[13px] font-semibold text-slate-900">
          当前租户知识库台账（{docs.length}）
        </div>
        <div className="table-wrapper">
          <table className="tian-table">
            <thead>
              <tr>
                <th>文档标题</th>
                <th>分类</th>
                <th>分片方式</th>
                <th>标签</th>
                <th>切片数</th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              {docs.length === 0 ? (
                <tr>
                  <td colSpan={6} className="py-12 text-center text-xs text-slate-400">
                    暂无知识库文档，左侧导入后即可在「智能对话」中自动引用回答
                  </td>
                </tr>
              ) : (
                docs.map((d) => (
                  <tr key={d.doc_id}>
                    <td className="font-medium text-slate-900">{d.title}</td>
                    <td>
                      <StatusTag tone="blue">{d.category}</StatusTag>
                    </td>
                    <td>
                      <StatusTag tone={d.chunk_strategy === 'parent_child' ? 'purple' : 'default'}>
                        {STRATEGY_ZH[d.chunk_strategy || 'paragraph'] || d.chunk_strategy}
                      </StatusTag>
                    </td>
                    <td>
                      <div className="flex flex-wrap gap-1">
                        {(d.tags || []).length === 0 ? (
                          <span className="text-[11px] text-slate-400">-</span>
                        ) : (
                          (d.tags || []).map((tg) => (
                            <span
                              key={tg}
                              className="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] text-slate-600"
                            >
                              {tg}
                            </span>
                          ))
                        )}
                      </div>
                    </td>
                    <td className="font-mono text-xs text-slate-500">{d.chunk_count} 段</td>
                    <td>
                      <Button
                        size="sm"
                        variant="danger"
                        icon={<Trash2 className="h-3 w-3" />}
                        loading={busy === `del-${d.doc_id}`}
                        onClick={() => void handleDelete(d.doc_id)}
                      >
                        删除
                      </Button>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
};
