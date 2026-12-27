import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { Award, CheckCircle2, Play, Plus, Trash2, XCircle } from 'lucide-react';
import { ModalDialog } from '../components/ModalDialog';
import { AiChartBlock, type ChartSpec } from '../components/ai/AiChartBlock';
import { Button } from '../components/ui/Button';
import { StatusTag } from '../components/ui/StatusTag';
import { toast } from '../components/ui/Toast';
import { apiClient } from '../lib/apiClient';

interface EvalCaseItem {
  id: string;
  name: string;
  category: string;
  prompt: string;
  expected_tools: string[];
  expected_keywords: string[];
  expect_chart: boolean;
  max_latency_ms: number;
}

interface EvalCaseResult {
  case_id: string;
  case_name: string;
  category: string;
  passed: boolean;
  score: number;
  tool_match: number;
  keyword_recall: number;
  chart_ok: boolean;
  latency_ms: number;
  total_tokens: number;
  actual_tools: string[];
  answer_preview: string;
  error: string;
  notes: string[];
}

interface EvalRunSummary {
  run_id: string;
  provider_id: string;
  provider_name: string;
  model_name: string;
  total_cases: number;
  passed_cases: number;
  pass_rate: number;
  avg_score: number;
  avg_latency_ms: number;
  total_tokens: number;
  created_at: number;
  results: EvalCaseResult[];
}

interface ProviderOption {
  id: string;
  name: string;
  is_default: boolean;
}

export const AiEvalPage: React.FC = () => {
  const [cases, setCases] = useState<EvalCaseItem[]>([]);
  const [runs, setRuns] = useState<EvalRunSummary[]>([]);
  const [providers, setProviders] = useState<ProviderOption[]>([]);
  const [providerId, setProviderId] = useState('');
  const [selectedRunId, setSelectedRunId] = useState('');
  const [running, setRunning] = useState(false);

  const [modalOpen, setModalOpen] = useState(false);
  const [cId, setCId] = useState('');
  const [cName, setCName] = useState('');
  const [cCat, setCCat] = useState('TOOL');
  const [cPrompt, setCPrompt] = useState('');
  const [cTools, setCTools] = useState('');
  const [cKeywords, setCKeywords] = useState('');
  const [cChart, setCChart] = useState(false);

  const loadAll = useCallback(async () => {
    const [cRes, rRes, pRes] = await Promise.all([
      apiClient.request<EvalCaseItem[]>('/ai-api/api/v1/ai/eval/cases'),
      apiClient.request<EvalRunSummary[]>('/ai-api/api/v1/ai/eval/runs'),
      apiClient.request<ProviderOption[]>('/ai-api/api/v1/ai/providers'),
    ]);
    setCases(cRes.data || []);
    const runList = rRes.data || [];
    setRuns(runList);
    if (runList.length > 0 && !selectedRunId) setSelectedRunId(runList[0].run_id);
    const provList = pRes.data || [];
    setProviders(provList);
    if (!providerId && provList.length > 0) {
      setProviderId((provList.find((p) => p.is_default) || provList[0]).id);
    }
  }, [providerId, selectedRunId]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const activeRun = runs.find((r) => r.run_id === selectedRunId) || runs[0];

  const comparisonChart: ChartSpec | null = useMemo(() => {
    if (runs.length === 0) return null;
    const recent = [...runs].slice(0, 8).reverse();
    return {
      type: 'bar',
      title: '历史回归评测得分与通过率对比',
      xAxis: recent.map((r) => `${r.model_name.slice(0, 12)} (${new Date(r.created_at * 1000).toLocaleTimeString().slice(0, 5)})`),
      series: [
        { name: '平均得分', data: recent.map((r) => r.avg_score) },
        { name: '通过率(%)', data: recent.map((r) => r.pass_rate) },
      ],
    };
  }, [runs]);

  const handleRunEval = async () => {
    if (!providerId) {
      toast.error('请先在「AI 智能中枢」配置至少一个模型渠道');
      return;
    }
    setRunning(true);
    try {
      const res = await apiClient.request<EvalRunSummary>('/ai-api/api/v1/ai/eval/runs', {
        method: 'POST',
        body: { provider_id: providerId, enable_thinking: false },
      });
      toast.success(`评测完成：通过 ${res.data.passed_cases}/${res.data.total_cases}，平均得分 ${res.data.avg_score}`);
      setSelectedRunId(res.data.run_id);
      await loadAll();
    } finally {
      setRunning(false);
    }
  };

  const handleCreateCase = async () => {
    if (!cId.trim() || !cName.trim() || !cPrompt.trim()) {
      toast.error('请填写用例 ID、名称与测试提问');
      return;
    }
    await apiClient.request('/ai-api/api/v1/ai/eval/cases', {
      method: 'POST',
      body: {
        id: cId.trim(),
        name: cName.trim(),
        category: cCat,
        prompt: cPrompt.trim(),
        expected_tools: cTools.split(/[,，\s]+/).map((s) => s.trim()).filter(Boolean),
        expected_keywords: cKeywords.split(/[,，\s]+/).map((s) => s.trim()).filter(Boolean),
        expect_chart: cChart,
      },
    });
    setModalOpen(false);
    setCId('');
    setCName('');
    setCPrompt('');
    setCTools('');
    setCKeywords('');
    setCChart(false);
    toast.success('评测用例已持久化保存');
    await loadAll();
  };

  const handleDeleteCase = async (id: string) => {
    await apiClient.request(`/ai-api/api/v1/ai/eval/cases/${id}`, { method: 'DELETE' });
    toast.success('用例已删除');
    await loadAll();
  };

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2.5">
          <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-gradient-to-br from-emerald-500 to-teal-600 text-white shadow-sm">
            <Award className="h-4 w-4" />
          </div>
          <div>
            <h1 className="text-[16px] font-semibold tracking-tight text-slate-900">AI 智能评测系统</h1>
            <p className="text-[11px] text-slate-500">
              确定性回归评测引擎：覆盖工具命中率、关键词召回、趋势图合规率、延迟与 Token 成本对比
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <select
            className="ant-input h-8 w-52 text-xs"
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
          <Button
            size="sm"
            variant="primary"
            icon={<Play className="h-3.5 w-3.5" />}
            loading={running}
            onClick={() => void handleRunEval()}
          >
            一键运行全量评测
          </Button>
          <Button size="sm" icon={<Plus className="h-3.5 w-3.5" />} onClick={() => setModalOpen(true)}>
            新增用例
          </Button>
        </div>
      </div>

      {/* KPI 汇总卡片 */}
      {activeRun && (
        <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
          <div className="ant-card p-3.5">
            <div className="text-[11px] text-slate-500">综合平均分</div>
            <div className="mt-1 text-2xl font-bold text-[#1677ff]">{activeRun.avg_score}</div>
          </div>
          <div className="ant-card p-3.5">
            <div className="text-[11px] text-slate-500">用例通过率</div>
            <div className="mt-1 text-2xl font-bold text-emerald-600">
              {activeRun.pass_rate}% <span className="text-xs font-normal text-slate-400">({activeRun.passed_cases}/{activeRun.total_cases})</span>
            </div>
          </div>
          <div className="ant-card p-3.5">
            <div className="text-[11px] text-slate-500">平均响应耗时</div>
            <div className="mt-1 text-2xl font-bold text-slate-800">{Math.round(activeRun.avg_latency_ms)} ms</div>
          </div>
          <div className="ant-card p-3.5">
            <div className="text-[11px] text-slate-500">总 Token 消耗</div>
            <div className="mt-1 text-2xl font-bold text-purple-600">{activeRun.total_tokens}</div>
          </div>
        </div>
      )}

      {/* 历史对比图 + 批次选择 */}
      {comparisonChart && (
        <div className="ant-card p-3">
          <AiChartBlock spec={comparisonChart} />
        </div>
      )}

      {/* 最新评测明细 */}
      {activeRun && (
        <div className="ant-card overflow-hidden">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 px-4 py-2.5 text-xs">
            <span className="font-semibold text-slate-900">
              评测明细：{activeRun.provider_name}（{activeRun.model_name}）
            </span>
            <select
              className="ant-input h-7 text-xs"
              value={activeRun.run_id}
              onChange={(e) => setSelectedRunId(e.target.value)}
            >
              {runs.map((r) => (
                <option key={r.run_id} value={r.run_id}>
                  {r.model_name} · 得分 {r.avg_score} · {new Date(r.created_at * 1000).toLocaleString()}
                </option>
              ))}
            </select>
          </div>
          <div className="table-wrapper">
            <table className="tian-table">
              <thead>
                <tr>
                  <th>用例</th>
                  <th>类型</th>
                  <th>结果</th>
                  <th>得分</th>
                  <th>实际调用工具</th>
                  <th>耗时</th>
                  <th>诊断说明</th>
                </tr>
              </thead>
              <tbody>
                {activeRun.results.map((r) => (
                  <tr key={r.case_id}>
                    <td className="font-medium text-slate-900">{r.case_name}</td>
                    <td><StatusTag tone="blue">{r.category}</StatusTag></td>
                    <td>
                      {r.passed ? (
                        <span className="inline-flex items-center gap-1 text-xs font-medium text-emerald-600">
                          <CheckCircle2 className="h-3.5 w-3.5" /> 通过
                        </span>
                      ) : (
                        <span className="inline-flex items-center gap-1 text-xs font-medium text-rose-600">
                          <XCircle className="h-3.5 w-3.5" /> 未通过
                        </span>
                      )}
                    </td>
                    <td className="font-mono text-xs font-semibold">{r.score}</td>
                    <td className="font-mono text-[11px] text-slate-600">
                      {r.actual_tools.length > 0 ? r.actual_tools.join(', ') : '-'}
                    </td>
                    <td className="font-mono text-xs text-slate-500">{Math.round(r.latency_ms)} ms</td>
                    <td className="max-w-[260px] text-[11px] text-slate-600">{r.error || r.notes.join('；')}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* 黄金评测集列表 */}
      <div className="ant-card overflow-hidden">
        <div className="border-b border-slate-100 px-4 py-2.5 text-[13px] font-semibold text-slate-900">
          黄金评测数据集（共 {cases.length} 条，SQLite 持久化）
        </div>
        <div className="table-wrapper">
          <table className="tian-table">
            <thead>
              <tr>
                <th>ID</th>
                <th>用例名称</th>
                <th>分类</th>
                <th>测试提问</th>
                <th>期望工具</th>
                <th>趋势图要求</th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              {cases.map((c) => (
                <tr key={c.id}>
                  <td className="font-mono text-[11px] text-slate-500">{c.id}</td>
                  <td className="font-medium text-slate-900">{c.name}</td>
                  <td><StatusTag tone="purple">{c.category}</StatusTag></td>
                  <td className="max-w-[260px] truncate text-xs text-slate-700">{c.prompt}</td>
                  <td className="font-mono text-[11px] text-slate-600">
                    {c.expected_tools.join(', ') || '-'}
                  </td>
                  <td>{c.expect_chart ? <StatusTag tone="green">必须出图</StatusTag> : '-'}</td>
                  <td>
                    <Button
                      size="sm"
                      variant="danger"
                      icon={<Trash2 className="h-3 w-3" />}
                      onClick={() => void handleDeleteCase(c.id)}
                    >
                      删除
                    </Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      <ModalDialog open={modalOpen} onClose={() => setModalOpen(false)} title="新增黄金评测用例">
        <div className="space-y-3 text-xs">
          <div className="grid grid-cols-2 gap-3">
            <label className="block">
              <span className="tian-required mb-1 block font-medium text-slate-700">用例 ID</span>
              <input className="ant-input w-full font-mono" value={cId} onChange={(e) => setCId(e.target.value)} placeholder="iot-alarm-check" />
            </label>
            <label className="block">
              <span className="mb-1 block font-medium text-slate-700">分类</span>
              <select className="ant-input w-full" value={cCat} onChange={(e) => setCCat(e.target.value)}>
                <option value="TOOL">工具调用</option>
                <option value="DATA_TREND">趋势分析</option>
                <option value="RAG">知识库问答</option>
                <option value="NL2DSL">NL2DSL 问数</option>
                <option value="SAFETY">安全防护</option>
              </select>
            </label>
          </div>
          <label className="block">
            <span className="tian-required mb-1 block font-medium text-slate-700">用例名称</span>
            <input className="ant-input w-full" value={cName} onChange={(e) => setCName(e.target.value)} placeholder="查询指定设备告警" />
          </label>
          <label className="block">
            <span className="tian-required mb-1 block font-medium text-slate-700">测试提问 (Prompt)</span>
            <textarea className="ant-input min-h-[70px] w-full" value={cPrompt} onChange={(e) => setCPrompt(e.target.value)} />
          </label>
          <div className="grid grid-cols-2 gap-3">
            <label className="block">
              <span className="mb-1 block font-medium text-slate-700">期望调用工具（逗号分隔）</span>
              <input className="ant-input w-full font-mono" value={cTools} onChange={(e) => setCTools(e.target.value)} placeholder="iot.list_telemetry" />
            </label>
            <label className="block">
              <span className="mb-1 block font-medium text-slate-700">期望关键词（逗号分隔）</span>
              <input className="ant-input w-full" value={cKeywords} onChange={(e) => setCKeywords(e.target.value)} placeholder="温度, 趋势" />
            </label>
          </div>
          <label className="inline-flex cursor-pointer items-center gap-2 text-slate-700">
            <input type="checkbox" checked={cChart} onChange={(e) => setCChart(e.target.checked)} />
            断言必须生成趋势图
          </label>
          <div className="flex justify-end gap-2 border-t border-slate-100 pt-3">
            <Button onClick={() => setModalOpen(false)}>取消</Button>
            <Button variant="primary" onClick={() => void handleCreateCase()}>保存用例</Button>
          </div>
        </div>
      </ModalDialog>
    </div>
  );
};
