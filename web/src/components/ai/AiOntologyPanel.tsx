import React, { useCallback, useEffect, useState } from 'react';
import { Database, Play, ShieldCheck } from 'lucide-react';
import { Button } from '../ui/Button';
import { StatusTag } from '../ui/StatusTag';
import { toast } from '../ui/Toast';
import { apiClient } from '../../lib/apiClient';

interface OntologyMetric {
  name: string;
  label: string;
  sql_expr: string;
  description?: string;
}

interface OntologyDimension {
  name: string;
  label: string;
  sql_column: string;
  data_type: string;
  filterable: boolean;
}

interface OntologyEntity {
  name: string;
  label: string;
  table_name: string;
  description: string;
  tenant_column: string;
  required_permission: string;
  max_limit: number;
  metrics: OntologyMetric[];
  dimensions: OntologyDimension[];
}

interface DslQueryResult {
  entity: string;
  compiled_sql: string;
  params: Record<string, unknown>;
  tenant_injected: boolean;
  read_only: boolean;
  columns: string[];
  rows: Array<Record<string, unknown>>;
  row_count: number;
  summary: string;
  elapsed_ms: number;
}

const PRESETS: Record<string, string> = {
  iot_alarm: JSON.stringify(
    {
      entity: 'iot_alarm',
      metrics: ['alarm_count', 'unhandled_count'],
      dimensions: ['severity', 'day'],
      filters: [{ field: 'severity', op: 'in', value: ['HIGH', 'CRITICAL'] }],
      time_range: 'last_7d',
      order_by: [{ field: 'alarm_count', dir: 'desc' }],
      limit: 20,
    },
    null,
    2
  ),
  iot_device: JSON.stringify(
    {
      entity: 'iot_device',
      metrics: ['device_count', 'online_count', 'offline_count'],
      dimensions: ['product_key', 'status'],
      filters: [],
      time_range: 'all',
      limit: 50,
    },
    null,
    2
  ),
  form_record: JSON.stringify(
    {
      entity: 'form_record',
      metrics: ['record_count', 'approved_count', 'pending_count'],
      dimensions: ['form_key', 'biz_status'],
      filters: [],
      time_range: 'last_30d',
      limit: 30,
    },
    null,
    2
  ),
  iam_user: JSON.stringify(
    {
      entity: 'iam_user',
      metrics: ['user_count', 'active_count'],
      dimensions: ['dept_name', 'status'],
      filters: [],
      time_range: 'all',
      limit: 50,
    },
    null,
    2
  ),
};

export const AiOntologyPanel: React.FC = () => {
  const [entities, setEntities] = useState<OntologyEntity[]>([]);
  const [selected, setSelected] = useState<string>('iot_alarm');
  const [dslText, setDslText] = useState<string>(PRESETS.iot_alarm);
  const [result, setResult] = useState<DslQueryResult | null>(null);
  const [busy, setBusy] = useState(false);

  const loadOntology = useCallback(async () => {
    const res = await apiClient.request<{ entities: OntologyEntity[] }>('/ai-api/api/v1/ai/ontology');
    setEntities(res.data?.entities || []);
  }, []);

  useEffect(() => {
    void loadOntology();
  }, [loadOntology]);

  const activeEntity = entities.find((e) => e.name === selected) || entities[0];

  const handleSelectEntity = (name: string) => {
    setSelected(name);
    if (PRESETS[name]) setDslText(PRESETS[name]);
    setResult(null);
  };

  const handleCompile = async () => {
    let parsed: Record<string, unknown>;
    try {
      parsed = JSON.parse(dslText) as Record<string, unknown>;
    } catch {
      toast.error('DSL JSON 格式不合法');
      return;
    }
    setBusy(true);
    try {
      const res = await apiClient.request<DslQueryResult>('/ai-api/api/v1/ai/data/query-dsl', {
        method: 'POST',
        body: parsed,
      });
      setResult(res.data);
      toast.success('NL2DSL 安全校验与参数化编译通过');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
      {/* 左侧 Ontology 业务实体目录 */}
      <div className="ant-card flex flex-col gap-3 p-4 lg:col-span-5">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-1.5 text-sm font-semibold text-slate-900">
            <Database className="h-4 w-4 text-[#1677ff]" />
            Ontology 语义本体目录
          </div>
          <StatusTag tone="green">白名单强隔离</StatusTag>
        </div>

        <div className="space-y-2">
          {entities.map((e) => {
            const active = e.name === activeEntity?.name;
            return (
              <button
                key={e.name}
                type="button"
                onClick={() => handleSelectEntity(e.name)}
                className={`w-full rounded-lg border p-3 text-left text-xs transition ${
                  active ? 'border-[#1677ff] bg-blue-50/50' : 'border-slate-200 hover:bg-slate-50'
                }`}
              >
                <div className="flex items-center justify-between">
                  <span className="font-semibold text-slate-900">
                    {e.label} <span className="font-mono text-[11px] font-normal text-slate-500">({e.name})</span>
                  </span>
                  <StatusTag tone="blue">{e.table_name}</StatusTag>
                </div>
                <p className="mt-1 text-[11px] text-slate-500">{e.description}</p>
                <div className="mt-2 flex flex-wrap gap-1">
                  {e.metrics.map((m) => (
                    <span key={m.name} className="rounded bg-emerald-50 px-1.5 py-0.5 text-[10px] text-emerald-700">
                      指标: {m.label}
                    </span>
                  ))}
                  {e.dimensions.map((d) => (
                    <span key={d.name} className="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] text-slate-600">
                      维度: {d.label}
                    </span>
                  ))}
                </div>
              </button>
            );
          })}
        </div>

        {activeEntity && (
          <div className="rounded-lg border border-slate-200 bg-slate-50 p-3 text-[11px] text-slate-600">
            <div className="font-semibold text-slate-800">安全策略（编译期强制生效）</div>
            <div className="mt-1">强制租户列：<code className="font-mono text-[#1677ff]">{activeEntity.tenant_column}</code></div>
            <div>所需权限：<code className="font-mono">{activeEntity.required_permission || '无'}</code></div>
            <div>单次行数上限：<code className="font-mono">{activeEntity.max_limit}</code></div>
          </div>
        )}
      </div>

      {/* 右侧 NL2DSL 编译器调试台 */}
      <div className="ant-card flex flex-col gap-3 p-4 lg:col-span-7">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <div className="text-sm font-semibold text-slate-900">NL2DSL 受控查询调试台</div>
            <p className="text-[11px] text-slate-500">
              AI 对话中只允许产出受限 JSON DSL，由确定性编译器校验白名单、绑定参数并强制注入租户隔离
            </p>
          </div>
          <Button
            size="sm"
            variant="primary"
            icon={<Play className="h-3.5 w-3.5" />}
            loading={busy}
            onClick={() => void handleCompile()}
          >
            校验并编译 SQL
          </Button>
        </div>

        <textarea
          className="ant-input min-h-[200px] w-full rounded-lg border border-slate-200 bg-slate-950 p-3 font-mono text-xs leading-relaxed text-emerald-300"
          value={dslText}
          onChange={(e) => setDslText(e.target.value)}
          spellCheck={false}
        />

        {result && (
          <div className="space-y-3 rounded-lg border border-emerald-200 bg-emerald-50/40 p-3 text-xs">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="inline-flex items-center gap-1.5 font-semibold text-emerald-800">
                <ShieldCheck className="h-4 w-4" />
                编译通过 · 已强制注入租户隔离 · 只读模式
              </span>
              <span className="font-mono text-[11px] text-slate-500">耗时 {result.elapsed_ms} ms</span>
            </div>

            <div>
              <div className="mb-1 text-[11px] font-medium text-slate-600">生成的参数化只读 SQL：</div>
              <pre className="overflow-x-auto rounded bg-slate-900 p-2.5 font-mono text-[11px] text-sky-200">
                {result.compiled_sql}
              </pre>
            </div>

            <div>
              <div className="mb-1 text-[11px] font-medium text-slate-600">绑定参数（绝不拼接进 SQL）：</div>
              <pre className="overflow-x-auto rounded bg-white p-2 font-mono text-[11px] text-slate-700">
                {JSON.stringify(result.params, null, 2)}
              </pre>
            </div>

            <div className="text-[11px] text-slate-600">{result.summary}</div>
          </div>
        )}
      </div>
    </div>
  );
};
