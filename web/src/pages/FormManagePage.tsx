import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { createForm } from '@formily/core';
import { Field, FormProvider } from '@formily/react';
import {
  AlignLeft,
  ArrowDown,
  ArrowUp,
  Building2,
  Calendar,
  CalendarRange,
  CheckSquare,
  CircleDot,
  Code2,
  Copy,
  DollarSign,
  Eye,
  FilePlus2,
  GripVertical,
  Hash,
  Heading,
  List,
  ListChecks,
  Play,
  Plus,
  RefreshCw,
  Send,
  Settings2,
  Table2,
  Trash2,
  Type,
  Users,
  Zap,
} from 'lucide-react';
import { ModalDialog } from '../components/ModalDialog';
import { Button } from '../components/ui/Button';
import { ProTable, type ProColumn } from '../components/ui/ProTable';
import { SearchCard } from '../components/ui/SearchCard';
import { StatusTag } from '../components/ui/StatusTag';
import { buildIndentedTenantOptions } from '../components/ui/TenantTree';
import { toast } from '../components/ui/Toast';
import { useApp } from '../context/AppContext';
import { apiClient } from '../lib/apiClient';
import {
  applyResponseMappings,
  buildActionBody,
  interpolateTemplate,
  isSafeInternalApiUrl,
  type ApiActionMethod,
  type FormApiActionConfig,
} from '../lib/formActions';
import type { DepartmentOut, TenantOut, UserOut } from '../types/api';

type WidgetKind =
  | 'text'
  | 'textarea'
  | 'number'
  | 'amount'
  | 'select'
  | 'radio'
  | 'multi_select'
  | 'user_select'
  | 'dept_select'
  | 'date'
  | 'date_range'
  | 'checkbox'
  | 'subtable'
  | 'section'
  | 'action_button';

type DataSourceMode = 'static' | 'dict' | 'api';
type ColSpan = 12 | 6 | 4;
type LinkageOp = 'eq' | 'neq' | 'gt' | 'lt' | 'contains';
type LinkageAction = 'show' | 'show_required' | 'hide';

interface LinkageRule {
  sourceKey: string;
  op: LinkageOp;
  value: string;
  action: LinkageAction;
}

interface DesignerField {
  id: string;
  key: string;
  title: string;
  kind: WidgetKind;
  required: boolean;
  placeholder: string;
  colSpan: ColSpan;
  defaultValue?: string;
  dataSourceMode: DataSourceMode;
  options: string[];
  dictTypeCode?: string;
  apiUrl?: string;
  apiLabelKey?: string;
  apiValueKey?: string;
  min?: number;
  max?: number;
  minLength?: number;
  maxLength?: number;
  pattern?: string;
  patternMessage?: string;
  subColumns?: string[];
  linkage?: LinkageRule;
  apiAction?: FormApiActionConfig;
}

interface FormDefinition {
  id: string;
  tenant_id: string;
  form_key: string;
  version: number;
  title: string;
  category: string;
  category_label?: string | null;
  category_color?: string | null;
  json_schema: {
    type?: string;
    required?: string[];
    properties?: Record<string, Record<string, unknown>>;
  };
  ui_schema: {
    layout?: string;
    fields?: Record<string, Record<string, unknown>>;
  };
  status: string;
  created_at: string;
}

interface DictCategoryItem {
  value: string;
  label: string;
  tag_color?: string | null;
}

interface FormRecordItem {
  id: string;
  record_no: string;
  form_key: string;
  form_version: number;
  title: string;
  biz_status: string;
  workflow_inst_id: string | null;
  form_data: Record<string, unknown>;
  created_at: string;
}

const REGEX_PRESETS: { label: string; pattern: string; msg: string }[] = [
  { label: '无限制', pattern: '', msg: '' },
  { label: '中国手机号', pattern: '^1[3-9]\\d{9}$', msg: '请输入正确的 11 位手机号' },
  { label: '电子邮箱', pattern: '^[^\\s@]+@[^\\s@]+\\.[^\\s@]+$', msg: '请输入正确的电子邮箱' },
  { label: '身份证号', pattern: '^\\d{17}[\\dXx]$', msg: '请输入正确的 18 位身份证号' },
  { label: '仅数字', pattern: '^\\d+$', msg: '仅允许输入数字' },
];

const WIDGET_PALETTE: {
  kind: WidgetKind;
  label: string;
  desc: string;
  icon: React.ComponentType<{ className?: string }>;
}[] = [
  { kind: 'text', label: '单行文本', desc: '姓名、标题、编号', icon: Type },
  { kind: 'textarea', label: '多行文本', desc: '说明、事由、备注', icon: AlignLeft },
  { kind: 'number', label: '数字输入', desc: '数量、天数、评分', icon: Hash },
  { kind: 'amount', label: '金额输入', desc: '报销、预算、费用', icon: DollarSign },
  { kind: 'select', label: '下拉选择', desc: '静态/字典/远程接口', icon: List },
  { kind: 'radio', label: '单选框组', desc: '单选切换', icon: CircleDot },
  { kind: 'multi_select', label: '多选框组', desc: '多项标签勾选', icon: ListChecks },
  { kind: 'user_select', label: '人员选择', desc: '联动系统用户接口', icon: Users },
  { kind: 'dept_select', label: '部门选择', desc: '联动组织部门接口', icon: Building2 },
  { kind: 'date', label: '日期选择', desc: '单一业务日期', icon: Calendar },
  { kind: 'date_range', label: '日期范围', desc: '开始 ~ 结束日期', icon: CalendarRange },
  { kind: 'checkbox', label: '确认开关', desc: '是/否勾选确认', icon: CheckSquare },
  { kind: 'subtable', label: '明细子表', desc: '多行动态明细录入', icon: Table2 },
  { kind: 'section', label: '分组标题', desc: '表单区块分隔标题', icon: Heading },
  { kind: 'action_button', label: '动作按钮', desc: '点击调用接口并回填', icon: Zap },
];

function evalLinkage(rule: LinkageRule | undefined, values: Record<string, unknown>): boolean {
  if (!rule || !rule.sourceKey) return true;
  const raw = values[rule.sourceKey];
  if (rule.op === 'eq') return String(raw ?? '') === rule.value;
  if (rule.op === 'neq') return String(raw ?? '') !== rule.value;
  if (rule.op === 'contains') return String(raw ?? '').includes(rule.value);
  const lv = Number(raw);
  const rv = Number(rule.value);
  if (Number.isNaN(lv) || Number.isNaN(rv)) return false;
  return rule.op === 'gt' ? lv > rv : lv < rv;
}

function fieldsToSchemas(fields: DesignerField[]) {
  const properties: Record<string, Record<string, unknown>> = {};
  const required: string[] = [];
  const uiFields: Record<string, Record<string, unknown>> = {};

  for (const f of fields) {
    const cleanKey = f.key.trim() || f.id;
    const prop: Record<string, unknown> = { title: f.title || cleanKey };

    if (f.kind === 'number' || f.kind === 'amount') {
      prop.type = 'number';
      if (typeof f.min === 'number' && !Number.isNaN(f.min)) prop.minimum = f.min;
      if (typeof f.max === 'number' && !Number.isNaN(f.max)) prop.maximum = f.max;
    } else if (f.kind === 'checkbox') {
      prop.type = 'boolean';
    } else if (f.kind === 'multi_select') {
      prop.type = 'array';
      prop.items = { type: 'string' };
    } else if (f.kind === 'date_range') {
      prop.type = 'object';
    } else if (f.kind === 'subtable') {
      prop.type = 'array';
      prop.items = { type: 'object' };
    } else {
      prop.type = 'string';
      if (typeof f.minLength === 'number' && !Number.isNaN(f.minLength)) prop.minLength = f.minLength;
      if (typeof f.maxLength === 'number' && !Number.isNaN(f.maxLength)) prop.maxLength = f.maxLength;
      if (f.pattern) prop.pattern = f.pattern;
    }

    if ((f.kind === 'select' || f.kind === 'radio') && f.dataSourceMode === 'static') {
      prop.enum = f.options.filter((o) => o.trim() !== '');
    }
    if (f.defaultValue !== undefined && f.defaultValue !== '') {
      prop.default = f.kind === 'number' || f.kind === 'amount' ? Number(f.defaultValue) : f.defaultValue;
    }

    properties[cleanKey] = prop;
    if (f.required && (!f.linkage || f.linkage.action === 'hide')) {
      required.push(cleanKey);
    }

    uiFields[cleanKey] = {
      component: f.kind,
      placeholder: f.placeholder,
      colSpan: f.colSpan,
      defaultValue: f.defaultValue,
      dataSourceMode: f.dataSourceMode,
      dictTypeCode: f.dictTypeCode,
      apiUrl: f.apiUrl,
      apiLabelKey: f.apiLabelKey,
      apiValueKey: f.apiValueKey,
      options: f.options,
      patternMessage: f.patternMessage,
      subColumns: f.subColumns,
      required: f.kind === 'section' || f.kind === 'action_button' ? false : f.required,
      linkage: f.linkage,
      apiAction: f.apiAction,
    };
  }

  return {
    json_schema: { type: 'object', required, properties },
    ui_schema: { layout: 'vertical', fields: uiFields },
  };
}

function schemasToFields(def: FormDefinition): DesignerField[] {
  const props = def.json_schema?.properties ?? {};
  const reqSet = new Set(def.json_schema?.required ?? []);
  const uiFields = def.ui_schema?.fields ?? {};
  return Object.entries(props).map(([key, meta], idx) => {
    const ui = uiFields[key] ?? {};
    const comp = String(ui.component || '');
    let kind: WidgetKind = 'text';
    if (
      [
        'text',
        'textarea',
        'number',
        'amount',
        'select',
        'radio',
        'multi_select',
        'user_select',
        'dept_select',
        'date',
        'date_range',
        'checkbox',
        'subtable',
        'section',
        'action_button',
      ].includes(comp)
    ) {
      kind = comp as WidgetKind;
    } else if (Array.isArray(meta.enum) && meta.enum.length > 0) {
      kind = 'select';
    } else if (meta.type === 'number' || meta.type === 'integer') {
      kind = 'number';
    } else if (meta.type === 'boolean') {
      kind = 'checkbox';
    }
    return {
      id: `f_${idx}_${key}`,
      key,
      title: String(meta.title || key),
      kind,
      required: Boolean(ui.required) || reqSet.has(key),
      placeholder: String(ui.placeholder || ''),
      colSpan: ((ui.colSpan as ColSpan) || (kind === 'textarea' || kind === 'subtable' ? 12 : 6)),
      defaultValue: ui.defaultValue !== undefined ? String(ui.defaultValue) : meta.default !== undefined ? String(meta.default) : '',
      dataSourceMode: (ui.dataSourceMode as DataSourceMode) || 'static',
      dictTypeCode: String(ui.dictTypeCode || ''),
      apiUrl: String(ui.apiUrl || ''),
      apiLabelKey: String(ui.apiLabelKey || 'name'),
      apiValueKey: String(ui.apiValueKey || 'id'),
      options: Array.isArray(ui.options)
        ? (ui.options as string[])
        : Array.isArray(meta.enum)
          ? (meta.enum as string[])
          : ['选项一', '选项二'],
      min: typeof meta.minimum === 'number' ? meta.minimum : undefined,
      max: typeof meta.maximum === 'number' ? meta.maximum : undefined,
      minLength: typeof meta.minLength === 'number' ? meta.minLength : undefined,
      maxLength: typeof meta.maxLength === 'number' ? meta.maxLength : undefined,
      pattern: typeof meta.pattern === 'string' ? meta.pattern : '',
      patternMessage: String(ui.patternMessage || ''),
      subColumns: Array.isArray(ui.subColumns) ? (ui.subColumns as string[]) : ['项目名称', '数量', '金额'],
      linkage: (ui.linkage as LinkageRule | undefined) ?? undefined,
      apiAction: (ui.apiAction as FormApiActionConfig | undefined) ?? undefined,
    };
  });
}

const DEFAULT_DESIGNER_FIELDS: DesignerField[] = [
  { id: 'f_1', key: 'applicant', title: '申请人', kind: 'user_select', required: true, placeholder: '', colSpan: 6, dataSourceMode: 'static', options: [] },
  { id: 'f_2', key: 'department', title: '所属部门', kind: 'dept_select', required: true, placeholder: '', colSpan: 6, dataSourceMode: 'static', options: [] },
  { id: 'f_3', key: 'urgency', title: '紧急程度', kind: 'radio', required: true, placeholder: '', colSpan: 6, dataSourceMode: 'static', options: ['常规申请', '紧急申请'], defaultValue: '常规申请' },
  { id: 'f_4', key: 'amount', title: '涉及金额（元）', kind: 'amount', required: true, placeholder: '0.00', colSpan: 6, dataSourceMode: 'static', options: [], min: 0 },
  {
    id: 'f_5',
    key: 'urgent_reason',
    title: '加急说明',
    kind: 'textarea',
    required: false,
    placeholder: '请说明为何需要加急处理',
    colSpan: 12,
    dataSourceMode: 'static',
    options: [],
    linkage: { sourceKey: 'urgency', op: 'eq', value: '紧急申请', action: 'show_required' },
  },
];

const FormilySchemaRenderer: React.FC<{
  def: FormDefinition;
  onSubmit: (values: Record<string, unknown>) => void;
  submitLabel?: string;
}> = ({ def, onSubmit, submitLabel = '提交表单' }) => {
  const form = useMemo(() => createForm({ validateFirst: true }), [def.id]);
  const [liveValues, setLiveValues] = useState<Record<string, unknown>>({});
  const [remoteOpts, setRemoteOpts] = useState<Record<string, { label: string; value: string }[]>>({});
  const [users, setUsers] = useState<UserOut[]>([]);
  const [depts, setDepts] = useState<DepartmentOut[]>([]);
  const [validationError, setValidationError] = useState<string | null>(null);

  const props = def.json_schema?.properties ?? {};
  const requiredSet = new Set(def.json_schema?.required ?? []);
  const uiFields = def.ui_schema?.fields ?? {};

  useEffect(() => {
    const initVals: Record<string, unknown> = {};
    for (const [k, meta] of Object.entries(props)) {
      if (meta.default !== undefined) initVals[k] = meta.default;
      const ui = uiFields[k] ?? {};
      if (ui.component === 'subtable') initVals[k] = [{}];
      if (ui.component === 'multi_select') initVals[k] = [];
      if (ui.component === 'date_range') initVals[k] = { start: '', end: '' };
    }
    setLiveValues(initVals);
    form.setValues(initVals);

    // Load IAM users/depts if used
    const comps = Object.values(uiFields).map((u) => u.component);
    if (comps.includes('user_select')) {
      void apiClient.get<UserOut[]>('/iam-api/api/v1/users').then((r) => setUsers(r.data)).catch(() => undefined);
    }
    if (comps.includes('dept_select') && def.tenant_id) {
      void apiClient
        .get<DepartmentOut[]>(`/iam-api/api/v1/departments?tenant_id=${encodeURIComponent(def.tenant_id)}`)
        .then((r) => setDepts(r.data))
        .catch(() => undefined);
    }

    for (const [fieldKey, ui] of Object.entries(uiFields)) {
      if (ui.dataSourceMode === 'dict' && ui.dictTypeCode) {
        void apiClient
          .get<{ label: string; value: string }[]>(
            `/iam-api/api/v1/dicts/items?type_code=${encodeURIComponent(String(ui.dictTypeCode))}&tree=false`
          )
          .then((res) =>
            setRemoteOpts((prev) => ({
              ...prev,
              [fieldKey]: res.data.map((it) => ({ label: it.label, value: it.value })),
            }))
          )
          .catch(() => undefined);
      } else if (ui.dataSourceMode === 'api' && ui.apiUrl) {
        const lKey = String(ui.apiLabelKey || 'name');
        const vKey = String(ui.apiValueKey || 'id');
        void apiClient
          .get<Record<string, unknown>[]>(String(ui.apiUrl))
          .then((res) => {
            if (!Array.isArray(res.data)) return;
            setRemoteOpts((prev) => ({
              ...prev,
              [fieldKey]: res.data.map((row) => ({
                label: String(row[lKey] ?? row[vKey] ?? ''),
                value: String(row[vKey] ?? ''),
              })),
            }));
          })
          .catch(() => undefined);
      }
    }
  }, [def.id]);

  const [runningActionKey, setRunningActionKey] = useState<string | null>(null);
  const { session, currentUser } = useApp();

  const executeFieldApiAction = useCallback(
    async (fieldName: string, action: FormApiActionConfig, currentValues: Record<string, unknown>) => {
      if (!action.url?.trim()) return;
      const ctx = {
        form: currentValues,
        tenant: { id: session?.effective_tenant_id || def.tenant_id, root_id: session?.root_tenant_id || def.tenant_id },
        user: { id: currentUser?.id || '', username: currentUser?.username || '' },
      };
      const resolvedUrl = interpolateTemplate(action.url, ctx, { encodeUrl: true });
      if (!isSafeInternalApiUrl(resolvedUrl)) {
        toast.error('仅允许调用平台内部网关接口（/iam-api、/iot-api、/ai-api 等）');
        return;
      }
      setRunningActionKey(fieldName);
      try {
        const payload = action.method !== 'GET' ? buildActionBody(action.bodyTemplate, ctx) : undefined;
        const res = await apiClient.request<unknown>(resolvedUrl, {
          method: action.method,
          body: payload,
        });
        const patch = applyResponseMappings(res.data, action.mappings || []);
        if (Object.keys(patch).length > 0) {
          setLiveValues((prev) => ({ ...prev, ...patch }));
          for (const [k, v] of Object.entries(patch)) {
            form.setValuesIn(k, v);
          }
        }
        toast.success(action.successMessage?.trim() || '接口调用成功');
      } catch (err) {
        toast.error(err instanceof Error ? err.message : '接口调用失败');
      } finally {
        setRunningActionKey(null);
      }
    },
    [currentUser?.id, currentUser?.username, def.tenant_id, form, session?.effective_tenant_id, session?.root_tenant_id]
  );

  const setVal = (name: string, val: unknown) => {
    setValidationError(null);
    const nextValues = { ...liveValues, [name]: val };
    setLiveValues(nextValues);
    form.setValuesIn(name, val);
    const fieldAction = uiFields[name]?.apiAction as FormApiActionConfig | undefined;
    if (fieldAction?.enabled && fieldAction.url?.trim() && String(uiFields[name]?.component) !== 'action_button') {
      void executeFieldApiAction(name, fieldAction, nextValues);
    }
  };

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    for (const [name, meta] of Object.entries(props)) {
      const ui = uiFields[name] ?? {};
      const rule = ui.linkage as LinkageRule | undefined;
      const matched = evalLinkage(rule, liveValues);
      if (rule?.action === 'hide' && matched) continue;
      if ((rule?.action === 'show' || rule?.action === 'show_required') && !matched) continue;
      const isReq = requiredSet.has(name) || Boolean(ui.required) || (rule?.action === 'show_required' && matched);
      const val = liveValues[name];
      if (isReq && (val === undefined || val === null || val === '' || (Array.isArray(val) && val.length === 0))) {
        setValidationError(`请填写必填项：${String(meta.title || name)}`);
        return;
      }
      if (typeof meta.pattern === 'string' && meta.pattern && val) {
        try {
          if (!new RegExp(meta.pattern).test(String(val))) {
            setValidationError(String(ui.patternMessage || `${String(meta.title || name)} 格式不正确`));
            return;
          }
        } catch {
          // ignore bad regex
        }
      }
    }
    onSubmit(liveValues);
  };

  return (
    <FormProvider form={form}>
      <form className="grid grid-cols-12 gap-3.5" onSubmit={handleSubmit}>
        {validationError && (
          <div className="col-span-12 rounded-md border border-[#ffccc7] bg-[#fff2f0] px-3 py-2 text-xs text-[#cf1322]">
            {validationError}
          </div>
        )}
        {Object.entries(props).map(([name, meta]) => {
          const ui = uiFields[name] ?? {};
          const rule = ui.linkage as LinkageRule | undefined;
          const matched = evalLinkage(rule, liveValues);
          if (rule?.action === 'hide' && matched) return null;
          if ((rule?.action === 'show' || rule?.action === 'show_required') && !matched) return null;

          const isReq =
            requiredSet.has(name) || Boolean(ui.required) || (rule?.action === 'show_required' && matched);
          const label = String(meta.title || name);
          const comp = String(ui.component || 'text');
          const spanClass =
            ui.colSpan === 4 ? 'col-span-12 sm:col-span-4' : ui.colSpan === 6 ? 'col-span-12 sm:col-span-6' : 'col-span-12';
          const selectItems =
            ui.dataSourceMode === 'dict' || ui.dataSourceMode === 'api'
              ? remoteOpts[name] ?? []
              : ((ui.options as string[]) ?? (meta.enum as string[]) ?? []).map((o) => ({ label: o, value: o }));

          if (comp === 'section') {
            return (
              <div key={name} className="col-span-12 border-b border-slate-200 pt-2 pb-1.5 text-[13px] font-semibold text-slate-800">
                {label}
              </div>
            );
          }
          if (comp === 'action_button') {
            const btnAction = ui.apiAction as FormApiActionConfig | undefined;
            return (
              <div key={name} className={`${spanClass} flex items-end pt-1`}>
                <Button
                  type="button"
                  variant="primary"
                  icon={<Zap className="h-3.5 w-3.5" />}
                  loading={runningActionKey === name}
                  onClick={() => {
                    if (btnAction) void executeFieldApiAction(name, btnAction, liveValues);
                  }}
                >
                  {label}
                </Button>
              </div>
            );
          }

          return (
            <Field
              key={name}
              name={name}
              component={[
                () => (
                  <div className={spanClass}>
                    <label className={`mb-1 block text-xs font-medium text-black/75 ${isReq ? 'tian-required' : ''}`}>
                      {label}
                    </label>
                    {comp === 'select' && (
                      <select
                        className="ant-input w-full"
                        value={String(liveValues[name] ?? '')}
                        onChange={(e) => setVal(name, e.target.value)}
                      >
                        <option value="">请选择{label}</option>
                        {selectItems.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
                      </select>
                    )}
                    {comp === 'radio' && (
                      <div className="flex flex-wrap gap-3 pt-1">
                        {selectItems.map((o) => (
                          <label key={o.value} className="inline-flex cursor-pointer items-center gap-1.5 text-xs">
                            <input
                              type="radio"
                              name={name}
                              checked={String(liveValues[name] ?? '') === o.value}
                              onChange={() => setVal(name, o.value)}
                            />
                            {o.label}
                          </label>
                        ))}
                      </div>
                    )}
                    {comp === 'multi_select' && (
                      <div className="flex flex-wrap gap-2 pt-1">
                        {selectItems.map((o) => {
                          const arr = Array.isArray(liveValues[name]) ? (liveValues[name] as string[]) : [];
                          const checked = arr.includes(o.value);
                          return (
                            <label key={o.value} className="inline-flex cursor-pointer items-center gap-1 rounded border border-[#e5e7eb] px-2 py-0.5 text-xs">
                              <input
                                type="checkbox"
                                checked={checked}
                                onChange={() =>
                                  setVal(name, checked ? arr.filter((x) => x !== o.value) : [...arr, o.value])
                                }
                              />
                              {o.label}
                            </label>
                          );
                        })}
                      </div>
                    )}
                    {comp === 'user_select' && (
                      <select
                        className="ant-input w-full"
                        value={String(liveValues[name] ?? '')}
                        onChange={(e) => setVal(name, e.target.value)}
                      >
                        <option value="">请选择人员</option>
                        {users.map((u) => <option key={u.id} value={u.id}>{u.display_name} ({u.username})</option>)}
                      </select>
                    )}
                    {comp === 'dept_select' && (
                      <select
                        className="ant-input w-full"
                        value={String(liveValues[name] ?? '')}
                        onChange={(e) => setVal(name, e.target.value)}
                      >
                        <option value="">请选择部门</option>
                        {depts.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
                      </select>
                    )}
                    {comp === 'date_range' && (
                      <div className="grid grid-cols-2 gap-2">
                        <input
                          type="date"
                          className="ant-input w-full text-xs"
                          value={String(((liveValues[name] as Record<string, string>) ?? {}).start ?? '')}
                          onChange={(e) =>
                            setVal(name, { ...((liveValues[name] as Record<string, string>) ?? {}), start: e.target.value })
                          }
                        />
                        <input
                          type="date"
                          className="ant-input w-full text-xs"
                          value={String(((liveValues[name] as Record<string, string>) ?? {}).end ?? '')}
                          onChange={(e) =>
                            setVal(name, { ...((liveValues[name] as Record<string, string>) ?? {}), end: e.target.value })
                          }
                        />
                      </div>
                    )}
                    {comp === 'subtable' && (() => {
                      const cols = Array.isArray(ui.subColumns) ? (ui.subColumns as string[]) : ['项目名称', '数量', '金额'];
                      const rows = Array.isArray(liveValues[name]) ? (liveValues[name] as Record<string, string>[]) : [{}];
                      return (
                        <div className="space-y-2 rounded-md border border-[#e5e7eb] p-2">
                          <div className="overflow-x-auto">
                            <table className="w-full text-xs">
                              <thead>
                                <tr className="bg-[#fafafa] text-black/65">
                                  {cols.map((c) => <th key={c} className="px-2 py-1 text-left font-medium">{c}</th>)}
                                  <th className="w-10 px-1 py-1" />
                                </tr>
                              </thead>
                              <tbody>
                                {rows.map((row, rIdx) => (
                                  <tr key={rIdx} className="border-t border-[#f0f0f0]">
                                    {cols.map((c) => (
                                      <td key={c} className="p-1">
                                        <input
                                          className="ant-input h-7 w-full px-2 text-xs"
                                          value={row[c] ?? ''}
                                          onChange={(e) => {
                                            const next = [...rows];
                                            next[rIdx] = { ...next[rIdx], [c]: e.target.value };
                                            setVal(name, next);
                                          }}
                                        />
                                      </td>
                                    ))}
                                    <td className="p-1 text-center">
                                      <Button
                                        variant="link-danger"
                                        size="xs"
                                        icon={<Trash2 className="h-3 w-3" />}
                                        onClick={() => setVal(name, rows.filter((_, i) => i !== rIdx))}
                                      />
                                    </td>
                                  </tr>
                                ))}
                              </tbody>
                            </table>
                          </div>
                          <Button
                            variant="default"
                            size="xs"
                            icon={<Plus className="h-3 w-3" />}
                            onClick={() => setVal(name, [...rows, {}])}
                          >
                            添加明细行
                          </Button>
                        </div>
                      );
                    })()}
                    {comp === 'checkbox' && (
                      <label className="inline-flex cursor-pointer items-center gap-2 text-xs text-black/75">
                        <input
                          type="checkbox"
                          checked={Boolean(liveValues[name])}
                          onChange={(e) => setVal(name, e.target.checked)}
                        />
                        确认{label}
                      </label>
                    )}
                    {comp === 'textarea' && (
                      <textarea
                        rows={3}
                        className="ant-input w-full"
                        placeholder={String(ui.placeholder || `请输入${label}`)}
                        value={String(liveValues[name] ?? '')}
                        onChange={(e) => setVal(name, e.target.value)}
                      />
                    )}
                    {['text', 'number', 'amount', 'date'].includes(comp) && (
                      <div className="relative">
                        {comp === 'amount' && (
                          <span className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-xs text-black/45">¥</span>
                        )}
                        <input
                          type={comp === 'number' || comp === 'amount' ? 'number' : comp === 'date' ? 'date' : 'text'}
                          min={typeof meta.minimum === 'number' ? meta.minimum : undefined}
                          max={typeof meta.maximum === 'number' ? meta.maximum : undefined}
                          minLength={typeof meta.minLength === 'number' ? meta.minLength : undefined}
                          maxLength={typeof meta.maxLength === 'number' ? meta.maxLength : undefined}
                          step={comp === 'amount' ? '0.01' : undefined}
                          className={`ant-input w-full ${comp === 'amount' ? 'pl-6' : ''}`}
                          placeholder={String(ui.placeholder || `请输入${label}`)}
                          value={String(liveValues[name] ?? '')}
                          onChange={(e) =>
                            setVal(
                              name,
                              comp === 'number' || comp === 'amount'
                                ? e.target.value === '' ? '' : Number(e.target.value)
                                : e.target.value
                            )
                          }
                        />
                      </div>
                    )}
                  </div>
                ),
              ]}
            />
          );
        })}
        <div className="col-span-12 flex justify-end border-t border-[#f0f0f0] pt-3">
          <Button type="submit" variant="primary" size="md" icon={<Send className="h-3.5 w-3.5" />}>
            {submitLabel}
          </Button>
        </div>
      </form>
    </FormProvider>
  );
};

export const FormManagePage: React.FC = () => {
  const { session } = useApp();
  const [subTab, setSubTab] = useState<'defs' | 'designer' | 'records'>('defs');
  const [defs, setDefs] = useState<FormDefinition[]>([]);
  const [boundWorkflowKeys, setBoundWorkflowKeys] = useState<Set<string>>(new Set());
  const [records, setRecords] = useState<FormRecordItem[]>([]);
  const [tenants, setTenants] = useState<TenantOut[]>([]);
  const [categoryOptions, setCategoryOptions] = useState<DictCategoryItem[]>([]);
  const [loading, setLoading] = useState(false);

  // List search filters
  const [defKeyword, setDefKeyword] = useState('');
  const [defCategoryFilter, setDefCategoryFilter] = useState('');
  const [defStatusFilter, setDefStatusFilter] = useState('');
  const [defTenantFilter, setDefTenantFilter] = useState('');
  const [recKeyword, setRecKeyword] = useState('');
  const [recStatusFilter, setRecStatusFilter] = useState('');

  const [previewDef, setPreviewDef] = useState<FormDefinition | null>(null);
  const [submitTitle, setSubmitTitle] = useState('');
  const [feedback, setFeedback] = useState<string | null>(null);

  const [editingId, setEditingId] = useState<string | null>(null);
  const [tenantId, setTenantId] = useState('');
  const [formKey, setFormKey] = useState('');
  const [title, setTitle] = useState('');
  const [category, setCategory] = useState('GENERAL');
  const [designerFields, setDesignerFields] = useState<DesignerField[]>(DEFAULT_DESIGNER_FIELDS);
  const [selectedFieldId, setSelectedFieldId] = useState<string | null>(DEFAULT_DESIGNER_FIELDS[0].id);
  const [designerMode, setDesignerMode] = useState<'visual' | 'json'>('visual');
  const [newOptionText, setNewOptionText] = useState('');

  const tenantOpts = useMemo(() => buildIndentedTenantOptions(tenants), [tenants]);
  const liveSchemas = useMemo(() => fieldsToSchemas(designerFields), [designerFields]);
  const selectedField = designerFields.find((f) => f.id === selectedFieldId) ?? null;

  const filteredDefs = useMemo(() => {
    const kw = defKeyword.trim().toLowerCase();
    return defs.filter((d) => {
      if (kw && !`${d.title} ${d.form_key} ${d.category_label ?? ''}`.toLowerCase().includes(kw)) return false;
      if (defCategoryFilter && d.category !== defCategoryFilter) return false;
      if (defStatusFilter && d.status !== defStatusFilter) return false;
      if (defTenantFilter && d.tenant_id !== defTenantFilter) return false;
      return true;
    });
  }, [defs, defKeyword, defCategoryFilter, defStatusFilter, defTenantFilter]);

  const filteredRecords = useMemo(() => {
    const kw = recKeyword.trim().toLowerCase();
    return records.filter((r) => {
      if (kw && !`${r.record_no} ${r.title} ${r.form_key}`.toLowerCase().includes(kw)) return false;
      if (recStatusFilter && r.biz_status !== recStatusFilter) return false;
      return true;
    });
  }, [records, recKeyword, recStatusFilter]);

  const loadData = useCallback(async () => {
    setLoading(true);
    try {
      const [dRes, rRes, tRes, catRes, wfRes] = await Promise.all([
        apiClient.get<FormDefinition[]>('/iam-api/api/v1/forms/definitions'),
        apiClient.get<FormRecordItem[]>('/iam-api/api/v1/forms/records'),
        apiClient.get<TenantOut[]>('/iam-api/api/v1/tenants'),
        apiClient
          .get<DictCategoryItem[]>('/iam-api/api/v1/dicts/items?type_code=form_category&tree=false')
          .catch(() => ({ data: [] as DictCategoryItem[] })),
        apiClient
          .get<Array<{ form_key?: string | null; is_published?: boolean }>>('/iam-api/api/v1/workflows/definitions')
          .catch(() => ({ data: [] as Array<{ form_key?: string | null; is_published?: boolean }> })),
      ]);
      setDefs(dRes.data);
      setBoundWorkflowKeys(
        new Set(
          wfRes.data
            .filter((w) => w.is_published && w.form_key)
            .map((w) => String(w.form_key))
        )
      );
      setRecords(rRes.data);
      setTenants(tRes.data);
      setCategoryOptions(catRes.data);
      if (!tenantId && tRes.data.length > 0) {
        const preferred = tRes.data.find((t) => t.code === 'group-a') || tRes.data[0];
        setTenantId(preferred.id);
      }
    } finally {
      setLoading(false);
    }
  }, [tenantId]);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  const openNewDesigner = () => {
    setEditingId(null);
    setFormKey('');
    setTitle('');
    setCategory('GENERAL');
    setDesignerFields(DEFAULT_DESIGNER_FIELDS.map((f, i) => ({ ...f, id: `new_${Date.now()}_${i}` })));
    setSelectedFieldId(null);
    setDesignerMode('visual');
    setSubTab('designer');
  };

  const openEditDesigner = (def: FormDefinition) => {
    const parsed = schemasToFields(def);
    setEditingId(def.id);
    setTenantId(def.tenant_id);
    setFormKey(def.form_key);
    setTitle(def.title);
    setCategory(def.category);
    setDesignerFields(parsed);
    setSelectedFieldId(parsed[0]?.id ?? null);
    setDesignerMode('visual');
    setSubTab('designer');
  };

  const [dragState, setDragState] = useState<
    { type: 'palette'; kind: WidgetKind } | { type: 'canvas'; id: string } | null
  >(null);
  const [dropTargetIdx, setDropTargetIdx] = useState<number | null>(null);
  const [apiTestLoading, setApiTestLoading] = useState(false);
  const [apiTestPreview, setApiTestPreview] = useState<string | null>(null);

  const buildNewWidget = (kind: WidgetKind, idx: number): DesignerField => {
    const meta = WIDGET_PALETTE.find((w) => w.kind === kind)!;
    return {
      id: `f_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 5)}`,
      key: `${kind}_${idx}`,
      title: kind === 'action_button' ? '调用接口' : kind === 'section' ? '分组标题' : `${meta.label}${idx}`,
      kind,
      required: false,
      placeholder: [
        'select',
        'radio',
        'multi_select',
        'date',
        'date_range',
        'checkbox',
        'user_select',
        'dept_select',
        'subtable',
        'section',
        'action_button',
      ].includes(kind)
        ? ''
        : `请输入${meta.label}`,
      colSpan: kind === 'textarea' || kind === 'subtable' || kind === 'date_range' || kind === 'section' ? 12 : 6,
      dataSourceMode: 'static',
      dictTypeCode: '',
      apiUrl: '',
      apiLabelKey: 'name',
      apiValueKey: 'id',
      options: ['select', 'radio', 'multi_select'].includes(kind) ? ['选项一', '选项二'] : [],
      subColumns: kind === 'subtable' ? ['项目名称', '数量', '金额'] : undefined,
      min: kind === 'amount' || kind === 'number' ? 0 : undefined,
      apiAction:
        kind === 'action_button'
          ? { enabled: true, method: 'GET', url: '/iam-api/api/v1/users', mappings: [], successMessage: '调用成功' }
          : undefined,
    };
  };

  const addWidget = (kind: WidgetKind, insertAt?: number) => {
    const item = buildNewWidget(kind, designerFields.length + 1);
    setDesignerFields((prev) => {
      if (insertAt === undefined || insertAt < 0 || insertAt >= prev.length) {
        return [...prev, item];
      }
      const next = [...prev];
      next.splice(insertAt, 0, item);
      return next;
    });
    setSelectedFieldId(item.id);
  };

  const reorderFieldTo = (sourceId: string, targetIdx: number) => {
    setDesignerFields((prev) => {
      const fromIdx = prev.findIndex((f) => f.id === sourceId);
      if (fromIdx < 0 || fromIdx === targetIdx) return prev;
      const copy = [...prev];
      const [moved] = copy.splice(fromIdx, 1);
      copy.splice(targetIdx, 0, moved);
      return copy;
    });
  };

  const handleTestFieldAction = async (action: FormApiActionConfig) => {
    if (!action.url?.trim()) {
      toast.error('请先填写接口路径');
      return;
    }
    const sampleForm: Record<string, unknown> = {};
    for (const f of designerFields) {
      sampleForm[f.key] = f.defaultValue ?? '';
    }
    const ctx = { form: sampleForm, tenant: { id: tenantId }, user: { id: session?.user_id || '' } };
    const resolvedUrl = interpolateTemplate(action.url, ctx, { encodeUrl: true });
    if (!isSafeInternalApiUrl(resolvedUrl)) {
      toast.error('仅允许测试平台内部网关接口（/iam-api、/iot-api、/ai-api 等）');
      return;
    }
    setApiTestLoading(true);
    try {
      const body = action.method !== 'GET' ? buildActionBody(action.bodyTemplate, ctx) : undefined;
      const res = await apiClient.request<unknown>(resolvedUrl, { method: action.method, body });
      const mapped = applyResponseMappings(res.data, action.mappings || []);
      setApiTestPreview(JSON.stringify({ mapped_fields: mapped, raw_response: res.data }, null, 2));
      toast.success('接口测试成功');
    } catch (err) {
      setApiTestPreview(err instanceof Error ? err.message : '调用失败');
      toast.error('接口测试失败');
    } finally {
      setApiTestLoading(false);
    }
  };

  const updateSelectedField = (patch: Partial<DesignerField>) => {
    if (!selectedFieldId) return;
    setDesignerFields((prev) => prev.map((f) => (f.id === selectedFieldId ? { ...f, ...patch } : f)));
  };

  const moveField = (id: string, dir: -1 | 1) => {
    setDesignerFields((prev) => {
      const i = prev.findIndex((f) => f.id === id);
      const j = i + dir;
      if (i < 0 || j < 0 || j >= prev.length) return prev;
      const copy = [...prev];
      [copy[i], copy[j]] = [copy[j], copy[i]];
      return copy;
    });
  };

  const duplicateField = (field: DesignerField) => {
    const clone: DesignerField = {
      ...field,
      id: `f_${Date.now().toString(36)}`,
      key: `${field.key}_copy`,
      title: `${field.title}（副本）`,
      options: [...field.options],
      subColumns: field.subColumns ? [...field.subColumns] : undefined,
    };
    setDesignerFields((prev) => [...prev, clone]);
    setSelectedFieldId(clone.id);
  };

  const removeField = (id: string) => {
    setDesignerFields((prev) => prev.filter((f) => f.id !== id));
    if (selectedFieldId === id) setSelectedFieldId(null);
  };

  const handleSaveDesigner = async (publishAfter: boolean) => {
    if (!title.trim() || !formKey.trim() || !tenantId) {
      setFeedback('请先填写表单名称、表单编码与所属单位。');
      return;
    }
    let savedId = editingId;
    if (editingId) {
      await apiClient.put(`/iam-api/api/v1/forms/definitions/${editingId}`, {
        title: title.trim(),
        category,
        ...liveSchemas,
      });
    } else {
      const created = await apiClient.post<FormDefinition>('/iam-api/api/v1/forms/definitions', {
        tenant_id: tenantId,
        form_key: formKey.trim(),
        title: title.trim(),
        category,
        ...liveSchemas,
      });
      savedId = created.data.id;
      setEditingId(savedId);
    }
    if (publishAfter && savedId) {
      await apiClient.post(`/iam-api/api/v1/forms/definitions/${savedId}/publish`, {});
      setFeedback(`表单「${title}」已保存并发布生效。`);
    } else {
      setFeedback(`表单「${title}」已保存为草稿。`);
    }
    setSubTab('defs');
    void loadData();
  };

  const handlePublish = async (id: string) => {
    await apiClient.post(`/iam-api/api/v1/forms/definitions/${id}/publish`, {});
    setFeedback('表单版本已发布生效。');
    void loadData();
  };

  const handleDelete = async (id: string) => {
    await apiClient.delete(`/iam-api/api/v1/forms/definitions/${id}`);
    setFeedback('已删除未使用的表单版本。');
    void loadData();
  };

  const handleSubmitFormRecord = async (values: Record<string, unknown>) => {
    if (!previewDef || !session) return;
    await apiClient.post('/iam-api/api/v1/forms/records', {
      tenant_id: previewDef.tenant_id,
      form_key: previewDef.form_key,
      title: submitTitle.trim() || `${previewDef.title} - ${new Date().toLocaleDateString()}`,
      reporter_id: session.user_id,
      form_data: values,
      start_workflow: boundWorkflowKeys.has(previewDef.form_key),
    });
    setPreviewDef(null);
    setSubmitTitle('');
    setSubTab('records');
    setFeedback('单据已通过联动与校验规则并成功提交。');
    void loadData();
  };

  const defColumns: ProColumn<FormDefinition>[] = [
    {
      key: 'title',
      title: '表单名称 / 编码',
      render: (r) => (
        <div>
          <div className="font-medium text-black/88">{r.title}</div>
          <div className="font-mono text-[11px] text-black/45">{r.form_key}</div>
        </div>
      ),
    },
    { key: 'version', title: '版本', render: (r) => <StatusTag tone="blue">v{r.version}</StatusTag> },
    { key: 'fields', title: '字段数', render: (r) => `${Object.keys(r.json_schema?.properties ?? {}).length} 项` },
    {
      key: 'category',
      title: '分类',
      render: (r) => {
        const matched = categoryOptions.find((c) => c.value === r.category);
        const label = r.category_label || matched?.label || r.category;
        const rawColor = r.category_color || matched?.tag_color || 'default';
        const tone = (['blue', 'green', 'orange', 'red', 'default'].includes(rawColor) ? rawColor : 'default') as
          | 'blue'
          | 'green'
          | 'orange'
          | 'red'
          | 'default';
        return <StatusTag tone={tone}>{label}</StatusTag>;
      },
    },
    {
      key: 'status',
      title: '状态',
      render: (r) => (
        <StatusTag tone={r.status === 'PUBLISHED' ? 'green' : r.status === 'DRAFT' ? 'orange' : 'default'}>
          {r.status === 'PUBLISHED' ? '已发布' : r.status === 'DRAFT' ? '草稿' : '已停用'}
        </StatusTag>
      ),
    },
    {
      key: 'actions',
      title: '操作',
      render: (r) => (
        <div className="flex flex-wrap items-center gap-2.5">
          <Button variant="link" size="xs" icon={<Settings2 className="h-3 w-3" />} onClick={() => openEditDesigner(r)}>
            设计
          </Button>
          <Button
            variant="link"
            size="xs"
            icon={<Eye className="h-3 w-3" />}
            onClick={() => {
              setSubmitTitle(`${r.title} 申请`);
              setPreviewDef(r);
            }}
          >
            预览填写
          </Button>
          {r.status !== 'PUBLISHED' && (
            <Button variant="link-success" size="xs" icon={<Play className="h-3 w-3" />} onClick={() => void handlePublish(r.id)}>
              发布
            </Button>
          )}
          <Button variant="link-danger" size="xs" icon={<Trash2 className="h-3 w-3" />} onClick={() => void handleDelete(r.id)}>
            删除
          </Button>
        </div>
      ),
    },
  ];

  const recColumns: ProColumn<FormRecordItem>[] = [
    { key: 'record_no', title: '单据编号', render: (r) => <span className="font-mono text-xs">{r.record_no}</span> },
    { key: 'title', title: '单据标题', render: (r) => r.title },
    { key: 'form_key', title: '表单版本', render: (r) => `${r.form_key} (v${r.form_version})` },
    {
      key: 'biz_status',
      title: '状态',
      render: (r) => (
        <StatusTag tone={r.biz_status === 'APPROVED' ? 'green' : r.biz_status === 'REJECTED' ? 'red' : r.biz_status === 'IN_APPROVAL' ? 'blue' : 'default'}>
          {r.biz_status === 'APPROVED' ? '已通过' : r.biz_status === 'REJECTED' ? '已驳回' : r.biz_status === 'IN_APPROVAL' ? '审批中' : '草稿'}
        </StatusTag>
      ),
    },
    { key: 'data', title: '提交内容', render: (r) => <span className="font-mono text-[11px] text-black/60">{JSON.stringify(r.form_data).slice(0, 72)}</span> },
  ];

  return (
    <div className="space-y-3.5">
      <div className="ant-card flex flex-wrap items-center justify-between gap-2 px-4 py-2.5">
        <div className="flex items-center gap-1.5">
          {([
            ['defs', '表单列表'],
            ['designer', editingId ? '可视化设计器（编辑中）' : '可视化设计器'],
            ['records', `已提交单据 (${records.length})`],
          ] as const).map(([key, label]) => (
            <Button key={key} variant={subTab === key ? 'primary' : 'ghost'} size="md" onClick={() => setSubTab(key)}>
              {label}
            </Button>
          ))}
        </div>
        <div className="flex items-center gap-2">
          <Button variant="default" size="sm" icon={<RefreshCw className="h-3.5 w-3.5" />} onClick={() => void loadData()}>
            刷新
          </Button>
          <Button variant="primary" size="sm" icon={<Plus className="h-3.5 w-3.5" />} onClick={openNewDesigner}>
            新建可视化表单
          </Button>
        </div>
      </div>

      {feedback && (
        <div className="flex items-center justify-between rounded-md border border-blue-200 bg-blue-50 px-3.5 py-2 text-xs text-blue-700">
          <span>{feedback}</span>
          <Button variant="link" size="xs" onClick={() => setFeedback(null)}>关闭</Button>
        </div>
      )}

      {subTab === 'defs' && (
        <div className="space-y-3">
          <SearchCard
            onReset={() => {
              setDefKeyword('');
              setDefCategoryFilter('');
              setDefStatusFilter('');
              setDefTenantFilter('');
            }}
          >
            <div className="flex items-center gap-2">
              <span className="shrink-0 text-xs text-black/65">关键字</span>
              <input
                className="ant-input h-8 w-48 px-2.5 text-xs"
                value={defKeyword}
                onChange={(e) => setDefKeyword(e.target.value)}
                placeholder="表单名称 / 编码"
              />
            </div>
            <div className="flex items-center gap-2">
              <span className="shrink-0 text-xs text-black/65">业务分类</span>
              <select
                className="ant-input h-8 w-36 px-2 text-xs"
                value={defCategoryFilter}
                onChange={(e) => setDefCategoryFilter(e.target.value)}
              >
                <option value="">全部分类</option>
                {categoryOptions.map((c) => (
                  <option key={c.value} value={c.value}>
                    {c.label}
                  </option>
                ))}
              </select>
            </div>
            <div className="flex items-center gap-2">
              <span className="shrink-0 text-xs text-black/65">状态</span>
              <select
                className="ant-input h-8 w-28 px-2 text-xs"
                value={defStatusFilter}
                onChange={(e) => setDefStatusFilter(e.target.value)}
              >
                <option value="">全部状态</option>
                <option value="PUBLISHED">已发布</option>
                <option value="DRAFT">草稿</option>
                <option value="DEPRECATED">已停用</option>
              </select>
            </div>
            <div className="flex items-center gap-2">
              <span className="shrink-0 text-xs text-black/65">所属单位</span>
              <select
                className="ant-input h-8 w-40 px-2 text-xs"
                value={defTenantFilter}
                onChange={(e) => setDefTenantFilter(e.target.value)}
              >
                <option value="">全部单位</option>
                {tenantOpts.map((t) => (
                  <option key={t.id} value={t.id}>
                    {t.label}
                  </option>
                ))}
              </select>
            </div>
          </SearchCard>
          <ProTable
            title={`动态表单模板（${filteredDefs.length} / ${defs.length}）`}
            columns={defColumns}
            data={filteredDefs}
            rowKey={(r) => r.id}
            loading={loading}
          />
        </div>
      )}

      {subTab === 'records' && (
        <div className="space-y-3">
          <SearchCard
            onReset={() => {
              setRecKeyword('');
              setRecStatusFilter('');
            }}
          >
            <div className="flex items-center gap-2">
              <span className="shrink-0 text-xs text-black/65">关键字</span>
              <input
                className="ant-input h-8 w-52 px-2.5 text-xs"
                value={recKeyword}
                onChange={(e) => setRecKeyword(e.target.value)}
                placeholder="单据编号 / 标题 / 表单编码"
              />
            </div>
            <div className="flex items-center gap-2">
              <span className="shrink-0 text-xs text-black/65">审批状态</span>
              <select
                className="ant-input h-8 w-32 px-2 text-xs"
                value={recStatusFilter}
                onChange={(e) => setRecStatusFilter(e.target.value)}
              >
                <option value="">全部状态</option>
                <option value="IN_APPROVAL">审批中</option>
                <option value="APPROVED">已通过</option>
                <option value="REJECTED">已驳回</option>
                <option value="DRAFT">草稿</option>
              </select>
            </div>
          </SearchCard>
          <ProTable
            title={`表单提交记录（${filteredRecords.length} / ${records.length}）`}
            columns={recColumns}
            data={filteredRecords}
            rowKey={(r) => r.id}
            loading={loading}
          />
        </div>
      )}

      {subTab === 'designer' && (
        <div className="space-y-3">
          <div className="ant-card flex flex-wrap items-end justify-between gap-3 px-4 py-3">
            <div className="grid flex-1 grid-cols-1 gap-3 sm:grid-cols-4">
              <div>
                <label className="tian-required mb-1 block text-xs font-medium text-black/70">所属单位</label>
                <select className="ant-input h-8.5 w-full px-2 text-xs" value={tenantId} onChange={(e) => setTenantId(e.target.value)} disabled={Boolean(editingId)}>
                  {tenantOpts.map((t) => <option key={t.id} value={t.id}>{t.label}</option>)}
                </select>
              </div>
              <div>
                <label className="tian-required mb-1 block text-xs font-medium text-black/70">表单名称</label>
                <input className="ant-input h-8.5 w-full px-2.5 text-xs" value={title} onChange={(e) => setTitle(e.target.value)} placeholder="如 通用采购申请单" />
              </div>
              <div>
                <label className="tian-required mb-1 block text-xs font-medium text-black/70">表单编码</label>
                <input className="ant-input h-8.5 w-full px-2.5 font-mono text-xs" value={formKey} onChange={(e) => setFormKey(e.target.value)} disabled={Boolean(editingId)} placeholder="如 purchase_request" />
              </div>
              <div>
                <label className="tian-required mb-1 block text-xs font-medium text-black/70">业务分类</label>
                <select className="ant-input h-8.5 w-full px-2 text-xs" value={category} onChange={(e) => setCategory(e.target.value)}>
                  {categoryOptions.map((opt) => (
                    <option key={opt.value} value={opt.value}>
                      {opt.label}（{opt.value}）
                    </option>
                  ))}
                  {category && !categoryOptions.some((opt) => opt.value === category) && (
                    <option value={category}>{category}</option>
                  )}
                </select>
              </div>
            </div>
            <div className="flex items-center gap-2">
              <Button variant="default" size="sm" icon={<Code2 className="h-3.5 w-3.5" />} onClick={() => setDesignerMode(designerMode === 'visual' ? 'json' : 'visual')}>
                {designerMode === 'visual' ? '查看 Schema' : '返回画布'}
              </Button>
              <Button variant="default" size="sm" icon={<FilePlus2 className="h-3.5 w-3.5" />} onClick={() => void handleSaveDesigner(false)}>
                存为草稿
              </Button>
              <Button variant="primary" size="sm" icon={<Play className="h-3.5 w-3.5" />} onClick={() => void handleSaveDesigner(true)}>
                保存并发布
              </Button>
            </div>
          </div>

          <div className="grid grid-cols-1 gap-3.5 lg:grid-cols-12">
            {/* Left Palette (Draggable Building Blocks) */}
            <div className="ant-card max-h-[660px] overflow-y-auto p-3 lg:col-span-3">
              <div className="mb-2.5 text-xs font-semibold text-slate-700">积木组件库</div>
              <div className="grid grid-cols-1 gap-1.5">
                {WIDGET_PALETTE.map((w) => {
                  const Icon = w.icon;
                  return (
                    <button
                      key={w.kind}
                      type="button"
                      draggable
                      onDragStart={(e) => {
                        e.dataTransfer.effectAllowed = 'copy';
                        e.dataTransfer.setData('text/plain', w.kind);
                        setDragState({ type: 'palette', kind: w.kind });
                      }}
                      onDragEnd={() => {
                        setDragState(null);
                        setDropTargetIdx(null);
                      }}
                      onClick={() => addWidget(w.kind)}
                      className="tian-card-hover flex cursor-grab items-center gap-2.5 rounded-lg border border-slate-200/80 bg-slate-50/70 px-2.5 py-1.5 text-left active:cursor-grabbing hover:border-[var(--brand-primary)] hover:bg-[var(--brand-primary-soft)]"
                    >
                      <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-md bg-white text-[var(--brand-primary)] shadow-xs">
                        <Icon className="h-3.5 w-3.5" />
                      </span>
                      <div className="min-w-0">
                        <div className="text-xs font-medium text-slate-800">{w.label}</div>
                        <div className="truncate text-[10px] text-slate-400">{w.desc}</div>
                      </div>
                      <GripVertical className="ml-auto h-3.5 w-3.5 text-slate-300" />
                    </button>
                  );
                })}
              </div>
            </div>

            {/* Center Canvas (Drag-to-Insert & Drag-to-Reorder) */}
            <div
              className="ant-card min-h-[540px] p-4 lg:col-span-6"
              onDragOver={(e) => {
                if (!dragState) return;
                e.preventDefault();
              }}
              onDrop={(e) => {
                e.preventDefault();
                if (dragState?.type === 'palette') {
                  addWidget(dragState.kind);
                }
                setDragState(null);
                setDropTargetIdx(null);
              }}
            >
              {designerMode === 'json' ? (
                <pre className="h-[520px] overflow-auto rounded-lg bg-[#0f172a] p-4 font-mono text-xs text-sky-100">
                  {JSON.stringify(liveSchemas, null, 2)}
                </pre>
              ) : (
                <div className="space-y-2.5">
                  <div className="flex items-center justify-between border-b border-slate-100 pb-2">
                    <span className="text-xs font-semibold text-slate-700">画布（{designerFields.length}）</span>
                  </div>
                  <div className="grid grid-cols-12 gap-2.5">
                    {designerFields.map((f, idx) => {
                      const active = f.id === selectedFieldId;
                      const isDropHere = dropTargetIdx === idx;
                      const colCls =
                        f.colSpan === 4 ? 'col-span-12 sm:col-span-4' : f.colSpan === 6 ? 'col-span-12 sm:col-span-6' : 'col-span-12';
                      return (
                        <div
                          key={f.id}
                          draggable
                          onDragStart={(e) => {
                            e.stopPropagation();
                            e.dataTransfer.effectAllowed = 'move';
                            e.dataTransfer.setData('text/plain', f.id);
                            setDragState({ type: 'canvas', id: f.id });
                          }}
                          onDragOver={(e) => {
                            e.preventDefault();
                            e.stopPropagation();
                            if (dropTargetIdx !== idx) setDropTargetIdx(idx);
                          }}
                          onDrop={(e) => {
                            e.preventDefault();
                            e.stopPropagation();
                            if (dragState?.type === 'palette') {
                              addWidget(dragState.kind, idx);
                            } else if (dragState?.type === 'canvas') {
                              reorderFieldTo(dragState.id, idx);
                            }
                            setDragState(null);
                            setDropTargetIdx(null);
                          }}
                          onDragEnd={() => {
                            setDragState(null);
                            setDropTargetIdx(null);
                          }}
                          onClick={() => {
                            setSelectedFieldId(f.id);
                            setApiTestPreview(null);
                          }}
                          className={`${colCls} group cursor-pointer rounded-lg border p-2.5 transition ${
                            isDropHere
                              ? 'border-2 border-dashed border-blue-500 bg-blue-50/60'
                              : active
                                ? 'border-[var(--brand-primary)] bg-[var(--brand-primary-soft)]/45 ring-2 ring-[var(--brand-primary)]/15'
                                : 'border-slate-200/80 bg-white hover:border-slate-300'
                          }`}
                        >
                          <div className="mb-1.5 flex items-center justify-between gap-1">
                            <div className="flex flex-wrap items-center gap-1">
                              <GripVertical className="h-3.5 w-3.5 cursor-grab text-slate-300 group-hover:text-slate-500" />
                              <span className={`text-xs font-medium text-slate-800 ${f.required ? 'tian-required' : ''}`}>
                                {f.title}
                              </span>
                              {f.apiAction?.enabled && <StatusTag tone="blue">API</StatusTag>}
                              {f.linkage?.sourceKey && <StatusTag tone="purple">联动</StatusTag>}
                              {f.kind === 'subtable' && <StatusTag tone="gold">子表</StatusTag>}
                            </div>
                            <div className="flex items-center gap-0.5 opacity-75 group-hover:opacity-100">
                              {([4, 6, 12] as ColSpan[]).map((sp) => (
                                <button
                                  key={sp}
                                  type="button"
                                  onClick={(e) => {
                                    e.stopPropagation();
                                    setDesignerFields((prev) =>
                                      prev.map((item) => (item.id === f.id ? { ...item, colSpan: sp } : item))
                                    );
                                  }}
                                  className={`rounded px-1 py-0.5 text-[10px] ${
                                    f.colSpan === sp ? 'bg-blue-600 text-white' : 'text-slate-400 hover:bg-slate-100'
                                  }`}
                                >
                                  {sp === 4 ? '1/3' : sp === 6 ? '1/2' : '整行'}
                                </button>
                              ))}
                              <button type="button" disabled={idx === 0} onClick={(e) => { e.stopPropagation(); moveField(f.id, -1); }} className="rounded p-1 hover:bg-black/5 disabled:opacity-25"><ArrowUp className="h-3 w-3" /></button>
                              <button type="button" disabled={idx === designerFields.length - 1} onClick={(e) => { e.stopPropagation(); moveField(f.id, 1); }} className="rounded p-1 hover:bg-black/5 disabled:opacity-25"><ArrowDown className="h-3 w-3" /></button>
                              <button type="button" onClick={(e) => { e.stopPropagation(); duplicateField(f); }} className="rounded p-1 hover:bg-black/5"><Copy className="h-3 w-3" /></button>
                              <button type="button" onClick={(e) => { e.stopPropagation(); removeField(f.id); }} className="rounded p-1 text-rose-500 hover:bg-rose-50"><Trash2 className="h-3 w-3" /></button>
                            </div>
                          </div>
                          {f.kind === 'section' ? (
                            <div className="border-b-2 border-slate-200 py-1 text-xs font-semibold text-slate-600">
                              {f.title}
                            </div>
                          ) : f.kind === 'action_button' ? (
                            <div className="inline-flex items-center gap-1.5 rounded-md bg-blue-600 px-3 py-1 text-xs font-medium text-white">
                              <Zap className="h-3 w-3" />
                              {f.title}
                            </div>
                          ) : (
                            <div className="rounded border border-slate-200 bg-slate-50/70 px-2.5 py-1.5 text-[11px] text-slate-400">
                              {f.kind === 'subtable'
                                ? `明细列：${(f.subColumns ?? []).join(' | ')}`
                                : f.kind === 'user_select'
                                  ? '系统用户'
                                  : f.kind === 'dept_select'
                                    ? '组织部门'
                                    : f.kind === 'date_range'
                                      ? '开始 ~ 结束日期'
                                      : f.placeholder || `${WIDGET_PALETTE.find((w) => w.kind === f.kind)?.label}`}
                            </div>
                          )}
                        </div>
                      );
                    })}
                  </div>
                </div>
              )}
            </div>

            {/* Right Inspector: Basics + Layout + Validation + DataSource + Linkage */}
            <div className="ant-card max-h-[640px] overflow-y-auto p-3.5 lg:col-span-3">
              <div className="mb-3 border-b border-[#f0f0f0] pb-2 text-xs font-semibold text-black/75">字段属性配置</div>
              {!selectedField ? (
                <div className="py-12 text-center text-xs text-black/40">请在中间画布点击任意字段</div>
              ) : (
                <div className="space-y-3 text-xs">
                  <div>
                    <label className="tian-required mb-1 block text-black/65">字段标题</label>
                    <input className="ant-input h-8 w-full px-2" value={selectedField.title} onChange={(e) => updateSelectedField({ title: e.target.value })} />
                  </div>
                  <div>
                    <label className="tian-required mb-1 block text-black/65">字段标识</label>
                    <input className="ant-input h-8 w-full px-2 font-mono" value={selectedField.key} onChange={(e) => updateSelectedField({ key: e.target.value.replace(/\s+/g, '_') })} />
                  </div>
                  <div className="grid grid-cols-2 gap-2">
                    <div>
                      <label className="mb-1 block text-black/65">布局宽度</label>
                      <select className="ant-input h-8 w-full px-1.5" value={selectedField.colSpan} onChange={(e) => updateSelectedField({ colSpan: Number(e.target.value) as ColSpan })}>
                        <option value={12}>整行 (12)</option>
                        <option value={6}>半行 (6)</option>
                        <option value={4}>1/3行 (4)</option>
                      </select>
                    </div>
                    <div>
                      <label className="mb-1 block text-black/65">默认值</label>
                      <input className="ant-input h-8 w-full px-2" value={selectedField.defaultValue ?? ''} onChange={(e) => updateSelectedField({ defaultValue: e.target.value })} />
                    </div>
                  </div>
                  <label className="flex cursor-pointer items-center justify-between rounded border border-[#f0f0f0] bg-[#fafbfc] px-2.5 py-1.5">
                    <span className="font-medium text-black/75">设为必填（红 *）</span>
                    <input type="checkbox" checked={selectedField.required} onChange={(e) => updateSelectedField({ required: e.target.checked })} />
                  </label>

                  {/* Validation Rules */}
                  {(selectedField.kind === 'text' || selectedField.kind === 'textarea') && (
                    <div className="space-y-2 border-t border-[#f0f0f0] pt-2.5">
                      <div className="font-semibold text-black/70">校验规则</div>
                      <div className="grid grid-cols-2 gap-2">
                        <input type="number" className="ant-input h-8 px-2" placeholder="最小长度" value={selectedField.minLength ?? ''} onChange={(e) => updateSelectedField({ minLength: e.target.value === '' ? undefined : Number(e.target.value) })} />
                        <input type="number" className="ant-input h-8 px-2" placeholder="最大长度" value={selectedField.maxLength ?? ''} onChange={(e) => updateSelectedField({ maxLength: e.target.value === '' ? undefined : Number(e.target.value) })} />
                      </div>
                      <select
                        className="ant-input h-8 w-full px-2"
                        value={REGEX_PRESETS.some((p) => p.pattern === (selectedField.pattern || '')) ? selectedField.pattern || '' : '__custom__'}
                        onChange={(e) => {
                          const p = REGEX_PRESETS.find((x) => x.pattern === e.target.value);
                          if (p) updateSelectedField({ pattern: p.pattern, patternMessage: p.msg });
                        }}
                      >
                        {REGEX_PRESETS.map((p) => <option key={p.label} value={p.pattern}>{p.label}</option>)}
                      </select>
                      <input className="ant-input h-8 w-full px-2 font-mono" placeholder="自定义正则（可选）" value={selectedField.pattern ?? ''} onChange={(e) => updateSelectedField({ pattern: e.target.value })} />
                      <input className="ant-input h-8 w-full px-2" placeholder="校验失败提示文案" value={selectedField.patternMessage ?? ''} onChange={(e) => updateSelectedField({ patternMessage: e.target.value })} />
                    </div>
                  )}

                  {(selectedField.kind === 'number' || selectedField.kind === 'amount') && (
                    <div className="grid grid-cols-2 gap-2 border-t border-[#f0f0f0] pt-2.5">
                      <input type="number" className="ant-input h-8 px-2" placeholder="最小值" value={selectedField.min ?? ''} onChange={(e) => updateSelectedField({ min: e.target.value === '' ? undefined : Number(e.target.value) })} />
                      <input type="number" className="ant-input h-8 px-2" placeholder="最大值" value={selectedField.max ?? ''} onChange={(e) => updateSelectedField({ max: e.target.value === '' ? undefined : Number(e.target.value) })} />
                    </div>
                  )}

                  {/* Subtable columns */}
                  {selectedField.kind === 'subtable' && (
                    <div className="space-y-1.5 border-t border-[#f0f0f0] pt-2.5">
                      <div className="font-semibold text-black/70">子表列名（逗号分隔）</div>
                      <input
                        className="ant-input h-8 w-full px-2"
                        value={(selectedField.subColumns ?? []).join(',')}
                        onChange={(e) => updateSelectedField({ subColumns: e.target.value.split(',').map((s) => s.trim()).filter(Boolean) })}
                      />
                    </div>
                  )}

                  {/* DataSource for select / radio / multi_select */}
                  {['select', 'radio', 'multi_select'].includes(selectedField.kind) && (
                    <div className="space-y-2 border-t border-[#f0f0f0] pt-2.5">
                      <div className="font-semibold text-black/70">选项数据源</div>
                      <select className="ant-input h-8 w-full px-2" value={selectedField.dataSourceMode} onChange={(e) => updateSelectedField({ dataSourceMode: e.target.value as DataSourceMode })}>
                        <option value="static">静态手填</option>
                        <option value="dict">系统字典接口</option>
                        <option value="api">自定义远程 API</option>
                      </select>
                      {selectedField.dataSourceMode === 'dict' && (
                        <input className="ant-input h-8 w-full px-2 font-mono" value={selectedField.dictTypeCode || ''} onChange={(e) => updateSelectedField({ dictTypeCode: e.target.value })} placeholder="如 business_category" />
                      )}
                      {selectedField.dataSourceMode === 'api' && (
                        <div className="space-y-1.5">
                          <input className="ant-input h-8 w-full px-2 font-mono" value={selectedField.apiUrl || ''} onChange={(e) => updateSelectedField({ apiUrl: e.target.value })} placeholder="/iam-api/api/v1/departments" />
                          <div className="grid grid-cols-2 gap-1.5">
                            <input className="ant-input h-8 px-2 font-mono" placeholder="显示字段" value={selectedField.apiLabelKey || 'name'} onChange={(e) => updateSelectedField({ apiLabelKey: e.target.value })} />
                            <input className="ant-input h-8 px-2 font-mono" placeholder="取值字段" value={selectedField.apiValueKey || 'id'} onChange={(e) => updateSelectedField({ apiValueKey: e.target.value })} />
                          </div>
                        </div>
                      )}
                      {selectedField.dataSourceMode === 'static' && (
                        <div className="space-y-1.5">
                          {selectedField.options.map((opt, idx) => (
                            <div key={`${opt}-${idx}`} className="flex gap-1">
                              <input
                                className="ant-input h-7 flex-1 px-2"
                                value={opt}
                                onChange={(e) => {
                                  const next = [...selectedField.options];
                                  next[idx] = e.target.value;
                                  updateSelectedField({ options: next });
                                }}
                              />
                              <Button variant="link-danger" size="xs" icon={<Trash2 className="h-3 w-3" />} onClick={() => updateSelectedField({ options: selectedField.options.filter((_, i) => i !== idx) })} />
                            </div>
                          ))}
                          <div className="flex gap-1">
                            <input className="ant-input h-7 flex-1 px-2" value={newOptionText} onChange={(e) => setNewOptionText(e.target.value)} placeholder="新增选项" />
                            <Button
                              variant="default"
                              size="xs"
                              onClick={() => {
                                if (!newOptionText.trim()) return;
                                updateSelectedField({ options: [...selectedField.options, newOptionText.trim()] });
                                setNewOptionText('');
                              }}
                            >
                              添加
                            </Button>
                          </div>
                        </div>
                      )}
                    </div>
                  )}

                  {/* Field Linkage Rules */}
                  <div className="space-y-2 border-t border-[#f0f0f0] pt-2.5">
                    <div className="font-semibold text-black/70">联动规则（条件显隐/必填）</div>
                    <select
                      className="ant-input h-8 w-full px-2"
                      value={selectedField.linkage?.sourceKey ?? ''}
                      onChange={(e) =>
                        updateSelectedField({
                          linkage: e.target.value
                            ? {
                                sourceKey: e.target.value,
                                op: selectedField.linkage?.op ?? 'eq',
                                value: selectedField.linkage?.value ?? '',
                                action: selectedField.linkage?.action ?? 'show_required',
                              }
                            : undefined,
                        })
                      }
                    >
                      <option value="">无联动（始终显示）</option>
                      {designerFields
                        .filter((df) => df.id !== selectedField.id)
                        .map((df) => <option key={df.id} value={df.key}>当「{df.title}」</option>)}
                    </select>
                    {selectedField.linkage?.sourceKey && (
                      <>
                        <div className="grid grid-cols-2 gap-1.5">
                          <select
                            className="ant-input h-8 px-1.5"
                            value={selectedField.linkage.op}
                            onChange={(e) => updateSelectedField({ linkage: { ...selectedField.linkage!, op: e.target.value as LinkageOp } })}
                          >
                            <option value="eq">等于</option>
                            <option value="neq">不等于</option>
                            <option value="gt">大于</option>
                            <option value="lt">小于</option>
                            <option value="contains">包含</option>
                          </select>
                          <input
                            className="ant-input h-8 px-2"
                            placeholder="目标值"
                            value={selectedField.linkage.value}
                            onChange={(e) => updateSelectedField({ linkage: { ...selectedField.linkage!, value: e.target.value } })}
                          />
                        </div>
                        <select
                          className="ant-input h-8 w-full px-2"
                          value={selectedField.linkage.action}
                          onChange={(e) => updateSelectedField({ linkage: { ...selectedField.linkage!, action: e.target.value as LinkageAction } })}
                        >
                          <option value="show_required">满足时：显示且必填</option>
                          <option value="show">满足时：显示</option>
                          <option value="hide">满足时：隐藏</option>
                        </select>
                      </>
                    )}
                  </div>

                  {/* API Action & Response Auto-Fill Configurator */}
                  {selectedField.kind !== 'section' && (
                    <div className="space-y-2 border-t border-slate-100 pt-2.5">
                      <div className="flex items-center justify-between">
                        <span className="font-semibold text-slate-700">
                          {selectedField.kind === 'action_button' ? '接口动作配置' : '值变更触发接口'}
                        </span>
                        {selectedField.kind !== 'action_button' && (
                          <label className="inline-flex items-center gap-1 text-[11px] text-slate-600">
                            <input
                              type="checkbox"
                              checked={Boolean(selectedField.apiAction?.enabled)}
                              onChange={(e) =>
                                updateSelectedField({
                                  apiAction: e.target.checked
                                    ? {
                                        enabled: true,
                                        method: selectedField.apiAction?.method ?? 'GET',
                                        url: selectedField.apiAction?.url ?? '/iam-api/api/v1/users',
                                        bodyTemplate: selectedField.apiAction?.bodyTemplate ?? '',
                                        mappings: selectedField.apiAction?.mappings ?? [],
                                        successMessage: selectedField.apiAction?.successMessage ?? '调用成功',
                                      }
                                    : undefined,
                                })
                              }
                            />
                            启用
                          </label>
                        )}
                      </div>

                      {(selectedField.kind === 'action_button' || selectedField.apiAction?.enabled) && (() => {
                        const act: FormApiActionConfig = selectedField.apiAction ?? {
                          enabled: true,
                          method: 'GET',
                          url: '/iam-api/api/v1/users',
                          mappings: [],
                        };
                        const setAct = (patch: Partial<FormApiActionConfig>) =>
                          updateSelectedField({ apiAction: { ...act, enabled: true, ...patch } });
                        return (
                          <div className="space-y-2">
                            <div className="grid grid-cols-3 gap-1.5">
                              <select
                                className="ant-input h-8 px-1.5 font-mono"
                                value={act.method}
                                onChange={(e) => setAct({ method: e.target.value as ApiActionMethod })}
                              >
                                <option value="GET">GET</option>
                                <option value="POST">POST</option>
                                <option value="PUT">PUT</option>
                              </select>
                              <input
                                className="ant-input col-span-2 h-8 px-2 font-mono text-[11px]"
                                placeholder="/iot-api/...?code={{form.code}}"
                                value={act.url}
                                onChange={(e) => setAct({ url: e.target.value })}
                              />
                            </div>
                            {act.method !== 'GET' && (
                              <textarea
                                rows={3}
                                className="ant-input w-full font-mono text-[11px]"
                                placeholder='{"id": "{{form.id}}", "tenant_id": "{{tenant.id}}"}'
                                value={act.bodyTemplate ?? ''}
                                onChange={(e) => setAct({ bodyTemplate: e.target.value })}
                              />
                            )}
                            <div className="space-y-1">
                              <div className="flex items-center justify-between text-[11px] text-slate-500">
                                <span>响应自动回填</span>
                                <button
                                  type="button"
                                  className="text-blue-600 hover:underline"
                                  onClick={() =>
                                    setAct({
                                      mappings: [...(act.mappings || []), { sourcePath: '0.display_name', targetFieldKey: '' }],
                                    })
                                  }
                                >
                                  + 添加映射
                                </button>
                              </div>
                              {(act.mappings || []).map((m, mIdx) => (
                                <div key={mIdx} className="flex items-center gap-1">
                                  <input
                                    className="ant-input h-7 flex-1 px-1.5 font-mono text-[11px]"
                                    placeholder="如 data.name"
                                    value={m.sourcePath}
                                    onChange={(e) => {
                                      const next = [...act.mappings];
                                      next[mIdx] = { ...m, sourcePath: e.target.value };
                                      setAct({ mappings: next });
                                    }}
                                  />
                                  <select
                                    className="ant-input h-7 flex-1 px-1 text-[11px]"
                                    value={m.targetFieldKey}
                                    onChange={(e) => {
                                      const next = [...act.mappings];
                                      next[mIdx] = { ...m, targetFieldKey: e.target.value };
                                      setAct({ mappings: next });
                                    }}
                                  >
                                    <option value="">目标字段</option>
                                    {designerFields
                                      .filter((df) => df.kind !== 'section' && df.kind !== 'action_button')
                                      .map((df) => (
                                        <option key={df.id} value={df.key}>
                                          {df.title}
                                        </option>
                                      ))}
                                  </select>
                                  <button
                                    type="button"
                                    className="p-1 text-rose-500 hover:bg-rose-50"
                                    onClick={() => setAct({ mappings: act.mappings.filter((_, i) => i !== mIdx) })}
                                  >
                                    <Trash2 className="h-3 w-3" />
                                  </button>
                                </div>
                              ))}
                            </div>
                            <Button
                              size="xs"
                              variant="default"
                              icon={<Play className="h-3 w-3" />}
                              loading={apiTestLoading}
                              onClick={() => void handleTestFieldAction(act)}
                            >
                              测试调用
                            </Button>
                            {apiTestPreview && (
                              <pre className="max-h-36 overflow-auto rounded bg-slate-950 p-2 font-mono text-[10px] text-emerald-300">
                                {apiTestPreview}
                              </pre>
                            )}
                          </div>
                        );
                      })()}
                    </div>
                  )}
                </div>
              )}
            </div>
          </div>
        </div>
      )}

      <ModalDialog open={previewDef !== null} title={`表单预览与填写：${previewDef?.title ?? ''}`} onClose={() => setPreviewDef(null)} maxWidthClass="w-[min(94vw,46rem)]">
        {previewDef && (
          <div className="space-y-3">
            <div>
              <label className="tian-required mb-1 block text-xs font-medium text-black/75">单据标题</label>
              <input className="ant-input h-8.5 w-full px-2.5" value={submitTitle} onChange={(e) => setSubmitTitle(e.target.value)} />
            </div>
            <FormilySchemaRenderer def={previewDef} onSubmit={handleSubmitFormRecord} submitLabel="校验并提交单据" />
          </div>
        )}
      </ModalDialog>
    </div>
  );
};
