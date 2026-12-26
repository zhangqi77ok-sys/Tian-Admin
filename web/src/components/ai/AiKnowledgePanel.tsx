import React, { useCallback, useEffect, useState } from 'react';
import { AlertCircle, FileUp, Trash2 } from 'lucide-react';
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

interface UploadReport {
  detected_format: string;
  parser_name: string;
  page_count: number;
  image_count: number;
  chunk_count: number;
  warnings?: string[];
}

interface SearchHit {
  doc_id: string;
  title: string;
  content: string;
  score: number;
  score_breakdown?: {
    vector_score?: number;
    bm25_score?: number;
    rrf_score?: number;
    rerank_score?: number;
    final_score?: number;
  };
  metadata?: { tags?: string[]; chunk_strategy?: string };
}

interface SearchResponse {
  query: string;
  mode: string;
  use_rerank: boolean;
  elapsed_ms: number;
  count: number;
  hits: SearchHit[];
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
  const [enableVlm, setEnableVlm] = useState(true);
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [content, setContent] = useState('');
  const [lastReport, setLastReport] = useState<UploadReport | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  // 混合检索调试状态
  const [testQuery, setTestQuery] = useState('');
  const [searchMode, setSearchMode] = useState<'hybrid' | 'semantic' | 'keyword'>('hybrid');
  const [useRerank, setUseRerank] = useState(true);
  const [searchRes, setSearchRes] = useState<SearchResponse | null>(null);

  const handleTestSearch = async () => {
    if (!testQuery.trim()) {
      toast.error('请输入要测试的检索问题');
      return;
    }
    setBusy('search');
    try {
      const res = await apiClient.request<SearchResponse>('/ai-api/api/v1/ai/rag/search', {
        method: 'POST',
        body: { query: testQuery.trim(), top_k: 5, mode: searchMode, use_rerank: useRerank },
      });
      setSearchRes(res.data);
    } finally {
      setBusy(null);
    }
  };

  const loadDocs = useCallback(async () => {
    const res = await apiClient.request<RagDocItem[]>('/ai-api/api/v1/ai/rag/documents');
    setDocs(res.data || []);
  }, []);

  useEffect(() => {
    void loadDocs();
  }, [loadDocs]);

  const handleIngest = async () => {
    if (selectedFile) {
      setBusy('ingest');
      try {
        const fd = new FormData();
        fd.append('file', selectedFile);
        fd.append('title', title.trim() || selectedFile.name.replace(/\.[^.]+$/, ''));
        fd.append('category', category);
        fd.append('chunk_strategy', strategy);
        fd.append('chunk_size', chunkSize);
        fd.append('chunk_overlap', chunkOverlap);
        fd.append('tags', tagsInput);
        fd.append('enable_vlm', String(enableVlm));

        const res = await apiClient.request<UploadReport>('/ai-api/api/v1/ai/rag/documents/upload', {
          method: 'POST',
          body: fd,
        });
        setLastReport(res.data);
        setSelectedFile(null);
        setTitle('');
        setTagsInput('');
        toast.success(`已自动识别为 ${res.data.detected_format.toUpperCase()} 并切片入库（${res.data.chunk_count} 段）`);
        await loadDocs();
      } finally {
        setBusy(null);
      }
      return;
    }

    if (!title.trim() || !content.trim()) {
      toast.error('请选择文件，或填写文档标题与正文内容');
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
      setLastReport(null);
      toast.success(`已按「${STRATEGY_ZH[strategy]}」切片入库（${res.data.chunk_count} 段）`);
      await loadDocs();
    } finally {
      setBusy(null);
    }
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
          <span className="text-[13px] font-semibold text-slate-900">导入知识文档（自动识别格式）</span>
        </div>

        {/* 文件上传区（魔数自动识别 PDF / Markdown / TXT / CSV / JSON） */}
        <label className="flex cursor-pointer flex-col items-center justify-center gap-1.5 rounded-lg border-2 border-dashed border-slate-200 bg-slate-50/70 px-4 py-4 text-center transition hover:border-[#1677ff] hover:bg-blue-50/40">
          <FileUp className="h-5 w-5 text-[#1677ff]" />
          <span className="font-medium text-slate-700">
            {selectedFile ? `已选择：${selectedFile.name}` : '点击选择文件（自动识别 PDF / MD / TXT / CSV / JSON）'}
          </span>
          <span className="text-[11px] text-slate-400">后端按文件头魔数自动路由解析策略（CSV 转表格、图文 PDF 走混合管道）</span>
          <input
            type="file"
            accept=".pdf,.md,.txt,.csv,.json,.docx"
            className="hidden"
            onChange={(e) => {
              const f = e.target.files?.[0] || null;
              setSelectedFile(f);
              if (f && !title.trim()) setTitle(f.name.replace(/\.[^.]+$/, ''));
            }}
          />
        </label>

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

        {/* 分片方式与图文 PDF 选项 */}
        <div className="space-y-2 rounded-md border border-slate-200 bg-slate-50/60 p-3">
          <div className="font-medium text-slate-700">分片与图文解析策略</div>
          <select
            className="ant-input w-full"
            value={strategy}
            onChange={(e) => setStrategy(e.target.value as 'paragraph' | 'fixed' | 'parent_child')}
          >
            <option value="parent_child">父子分片（推荐：子块精准检索 + 返回完整父段）</option>
            <option value="paragraph">按段落自然切分</option>
            <option value="fixed">固定长度 + 重叠窗口</option>
          </select>
          {strategy !== 'paragraph' && (
            <div className="grid grid-cols-2 gap-2">
              <label>
                <span className="mb-0.5 block text-[11px] text-slate-500">切片大小（字符）</span>
                <input className="ant-input w-full font-mono" value={chunkSize} onChange={(e) => setChunkSize(e.target.value)} />
              </label>
              <label>
                <span className="mb-0.5 block text-[11px] text-slate-500">重叠窗口（字符）</span>
                <input className="ant-input w-full font-mono" value={chunkOverlap} onChange={(e) => setChunkOverlap(e.target.value)} />
              </label>
            </div>
          )}
          <label className="inline-flex cursor-pointer items-center gap-2 pt-0.5 text-[11px] text-slate-600">
            <input type="checkbox" checked={enableVlm} onChange={(e) => setEnableVlm(e.target.checked)} />
            图文混排 PDF 自动提取图片并启用视觉理解 / OCR 预留钩子
          </label>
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

        {!selectedFile && (
          <textarea
            rows={4}
            className="ant-input w-full"
            placeholder="或直接粘贴文本内容..."
            value={content}
            onChange={(e) => setContent(e.target.value)}
          />
        )}

        <Button variant="primary" loading={busy === 'ingest'} onClick={() => void handleIngest()}>
          {selectedFile ? '解析并切片入库' : '切片入库'}
        </Button>

        {lastReport && (
          <div className="space-y-1 rounded-md border border-blue-200 bg-blue-50/60 p-3 text-[11px] text-slate-700">
            <div className="font-semibold text-[#1677ff]">
              自动识别：{lastReport.detected_format.toUpperCase()} · 解析器：{lastReport.parser_name}
            </div>
            <div>
              页数：{lastReport.page_count} · 检测到图片：{lastReport.image_count} · 生成切片：{lastReport.chunk_count} 段
            </div>
            {(lastReport.warnings || []).map((w, i) => (
              <div key={i} className="flex items-start gap-1 text-amber-700">
                <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                <span>{w}</span>
              </div>
            ))}
          </div>
        )}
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
                    暂无知识库文档，左侧上传任意支持格式文件即可自动解析入库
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
                            <span key={tg} className="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] text-slate-600">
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

        {/* 混合检索与重排测试台 */}
        <div className="border-t border-slate-200 bg-slate-50/70 p-4">
          <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
            <span className="text-xs font-semibold text-slate-800">
              检索效果测试（语义向量 + Okapi BM25 + RRF 融合 + 重排）
            </span>
            <div className="flex flex-wrap items-center gap-2 text-xs">
              <select
                className="ant-select h-7 rounded border border-slate-200 bg-white px-2 text-xs"
                value={searchMode}
                onChange={(e) => setSearchMode(e.target.value as 'hybrid' | 'semantic' | 'keyword')}
              >
                <option value="hybrid">混合检索 (RRF)</option>
                <option value="semantic">仅语义向量</option>
                <option value="keyword">仅关键词 (BM25)</option>
              </select>
              <label className="inline-flex cursor-pointer items-center gap-1 text-slate-700">
                <input
                  type="checkbox"
                  checked={useRerank}
                  onChange={(e) => setUseRerank(e.target.checked)}
                />
                启用重排 (Rerank)
              </label>
            </div>
          </div>
          <div className="flex gap-2">
            <input
              className="ant-input h-8 flex-1 rounded border border-slate-200 bg-white px-2.5 text-xs"
              placeholder="输入测试问题，查看多路召回与重排分数拆解..."
              value={testQuery}
              onChange={(e) => setTestQuery(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') void handleTestSearch();
              }}
            />
            <Button size="sm" variant="primary" loading={busy === 'search'} onClick={() => void handleTestSearch()}>
              测试检索
            </Button>
          </div>
          {searchRes && (
            <div className="mt-3 space-y-2">
              <div className="text-[11px] text-slate-500">
                命中 {searchRes.count} 条 · 模式 {searchRes.mode} · 重排 {searchRes.use_rerank ? '开启' : '关闭'} · 耗时 {searchRes.elapsed_ms} ms
              </div>
              {searchRes.hits.length === 0 ? (
                <div className="rounded border border-dashed border-slate-300 bg-white p-3 text-center text-xs text-slate-400">
                  未命中相关切片
                </div>
              ) : (
                searchRes.hits.map((hit, idx) => (
                  <div key={`${hit.doc_id}-${idx}`} className="rounded-lg border border-slate-200 bg-white p-2.5 text-xs">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="font-semibold text-slate-800">
                        #{idx + 1} {hit.title}
                      </span>
                      <div className="flex flex-wrap gap-1.5 font-mono text-[10px]">
                        <StatusTag tone="blue">总分 {hit.score}</StatusTag>
                        {hit.score_breakdown?.vector_score !== undefined && (
                          <span className="rounded bg-slate-100 px-1.5 py-0.5 text-slate-600">
                            向量 {hit.score_breakdown.vector_score}
                          </span>
                        )}
                        {hit.score_breakdown?.bm25_score !== undefined && (
                          <span className="rounded bg-slate-100 px-1.5 py-0.5 text-slate-600">
                            BM25 {hit.score_breakdown.bm25_score}
                          </span>
                        )}
                        {hit.score_breakdown?.rrf_score !== undefined && (
                          <span className="rounded bg-purple-50 px-1.5 py-0.5 text-purple-700">
                            RRF {hit.score_breakdown.rrf_score}
                          </span>
                        )}
                        {hit.score_breakdown?.rerank_score !== undefined && (
                          <span className="rounded bg-emerald-50 px-1.5 py-0.5 text-emerald-700">
                            重排 {hit.score_breakdown.rerank_score}
                          </span>
                        )}
                      </div>
                    </div>
                    <p className="mt-1.5 line-clamp-3 whitespace-pre-wrap text-[11px] leading-relaxed text-slate-600">
                      {hit.content}
                    </p>
                  </div>
                ))
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  );
};
