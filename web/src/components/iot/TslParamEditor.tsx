import { useState, type ReactNode } from 'react';
import { Box, Download, Plus, Settings2, Trash2, Upload, Zap } from 'lucide-react';
import { Button } from '../ui/Button';
import type {
  TslDataType,
  TslEnumSpec,
  TslEvent,
  TslParam,
  TslService,
} from '../../lib/tsl';

const DATA_TYPES: Array<{ value: TslDataType; label: string }> = [
  { value: 'float', label: '浮点数 float' },
  { value: 'int', label: '整数 int' },
  { value: 'bool', label: '布尔 bool' },
  { value: 'string', label: '字符串 string' },
  { value: 'enum', label: '枚举 enum' },
  { value: 'struct', label: '结构体 struct' },
];

type WorkbenchSection = 'properties' | 'events' | 'services';
type WorkbenchItem = TslParam | TslEvent | TslService;

interface FieldProps {
  label: string;
  required?: boolean;
  children: ReactNode;
}

function Field({ label, required = false, children }: FieldProps) {
  return (
    <label className="block">
      <span className={`mb-1 block text-[11px] font-medium text-black/60 ${required ? 'tian-required' : ''}`}>
        {label}
      </span>
      {children}
    </label>
  );
}

interface TslParamFormProps {
  value: TslParam;
  onChange: (next: TslParam) => void;
  onRemove?: () => void;
  title?: string;
  showAccess?: boolean;
  compact?: boolean;
}

export function TslParamForm({
  value,
  onChange,
  onRemove,
  title,
  showAccess = false,
  compact = false,
}: TslParamFormProps) {
  const patch = (next: Partial<TslParam>) => onChange({ ...value, ...next });
  const enumSpecs = value.enum_specs ?? [];
  const fields = value.fields ?? [];

  const updateEnum = (index: number, next: Partial<TslEnumSpec>) => {
    patch({
      enum_specs: enumSpecs.map((item, i) => (i === index ? { ...item, ...next } : item)),
    });
  };

  return (
    <div className={compact ? 'space-y-3 rounded-lg border border-[#e5e9f0] bg-white p-3' : 'space-y-4'}>
      {(title || onRemove) && (
        <div className="flex items-center justify-between gap-2">
          {title && <span className="text-xs font-semibold text-black/75">{title}</span>}
          {onRemove && (
            <Button variant="link-danger" size="xs" icon={<Trash2 className="h-3 w-3" />} onClick={onRemove}>
              删除
            </Button>
          )}
        </div>
      )}

      <div className="grid grid-cols-2 gap-3">
        <Field label="编码" required>
          <input
            className="ant-input h-9 w-full px-2.5 font-mono"
            placeholder="temperature"
            value={value.code}
            onChange={(e) => patch({ code: e.target.value })}
          />
        </Field>
        <Field label="名称" required>
          <input
            className="ant-input h-9 w-full px-2.5"
            placeholder="环境温度"
            value={value.name}
            onChange={(e) => patch({ name: e.target.value })}
          />
        </Field>
        <Field label="数据类型">
          <select
            className="ant-input h-9 w-full px-2"
            value={value.data_type}
            onChange={(e) => patch({ data_type: e.target.value as TslDataType })}
          >
            {DATA_TYPES.map((item) => (
              <option key={item.value} value={item.value}>{item.label}</option>
            ))}
          </select>
        </Field>
        <Field label="单位">
          <input
            className="ant-input h-9 w-full px-2.5"
            placeholder="°C"
            value={value.unit ?? ''}
            onChange={(e) => patch({ unit: e.target.value })}
          />
        </Field>
        {showAccess && (
          <Field label="读写权限">
            <select
              className="ant-input h-9 w-full px-2"
              value={value.access ?? 'r'}
              onChange={(e) => patch({ access: e.target.value })}
            >
              <option value="r">只读</option>
              <option value="rw">读写</option>
              <option value="w">只写</option>
            </select>
          </Field>
        )}
        <Field label="是否必填">
          <span className="flex h-9 items-center gap-2 rounded-md border border-[#d9d9d9] bg-white px-2.5 text-xs text-black/70">
            <input
              type="checkbox"
              checked={value.required ?? false}
              onChange={(e) => patch({ required: e.target.checked })}
            />
            设备上报时必须包含
          </span>
        </Field>
      </div>

      {(value.data_type === 'int' || value.data_type === 'float') && (
        <div className="grid grid-cols-3 gap-3">
          <Field label="最小值">
            <input
              className="ant-input h-9 w-full px-2.5 font-mono"
              placeholder="-20"
              value={value.min ?? ''}
              onChange={(e) => patch({ min: e.target.value })}
            />
          </Field>
          <Field label="最大值">
            <input
              className="ant-input h-9 w-full px-2.5 font-mono"
              placeholder="40"
              value={value.max ?? ''}
              onChange={(e) => patch({ max: e.target.value })}
            />
          </Field>
          <Field label="步长">
            <input
              className="ant-input h-9 w-full px-2.5 font-mono"
              placeholder="0.1"
              value={value.step ?? ''}
              onChange={(e) => patch({ step: e.target.value })}
            />
          </Field>
        </div>
      )}

      <Field label="描述">
        <input
          className="ant-input h-9 w-full px-2.5"
          placeholder="说明这个参数的用途"
          value={value.description ?? ''}
          onChange={(e) => patch({ description: e.target.value })}
        />
      </Field>

      {value.data_type === 'enum' && (
        <section className="rounded-lg border border-[#f0e2d8] bg-[#fffaf6] p-3">
          <div className="mb-2 flex items-center justify-between">
            <div>
              <div className="font-medium text-black/75">枚举值</div>
              <div className="text-[11px] text-black/45">设备实际值与显示名称</div>
            </div>
            <Button
              variant="link"
              size="xs"
              icon={<Plus className="h-3 w-3" />}
              onClick={() => patch({ enum_specs: [...enumSpecs, { value: '', name: '' }] })}
            >
              添加枚举
            </Button>
          </div>
          <div className="space-y-2">
            {enumSpecs.length === 0 && <div className="py-2 text-center text-[11px] text-black/35">暂无枚举值</div>}
            {enumSpecs.map((spec, index) => (
              <div key={index} className="grid grid-cols-[100px_minmax(0,1fr)_auto] gap-2">
                <input
                  aria-label="枚举值"
                  className="ant-input h-8 px-2 font-mono"
                  placeholder="值"
                  value={spec.value}
                  onChange={(e) => updateEnum(index, { value: e.target.value })}
                />
                <input
                  aria-label="枚举名称"
                  className="ant-input h-8 px-2"
                  placeholder="显示名称"
                  value={spec.name || spec.label || ''}
                  onChange={(e) => updateEnum(index, { name: e.target.value })}
                />
                <Button
                  variant="link-danger"
                  size="xs"
                  onClick={() => patch({ enum_specs: enumSpecs.filter((_, i) => i !== index) })}
                >
                  删除
                </Button>
              </div>
            ))}
          </div>
        </section>
      )}

      {value.data_type === 'struct' && (
        <section className="rounded-lg border border-[#dfe7f1] bg-[#f8fafc] p-3">
          <div className="mb-2 flex items-center justify-between">
            <div>
              <div className="font-medium text-black/75">子字段</div>
              <div className="text-[11px] text-black/45">结构体包含的数据字段</div>
            </div>
            <Button
              variant="link"
              size="xs"
              icon={<Plus className="h-3 w-3" />}
              onClick={() => patch({
                fields: [...fields, { code: '', name: '', data_type: 'float' }],
              })}
            >
              添加子字段
            </Button>
          </div>
          <div className="space-y-2">
            {fields.length === 0 && <div className="py-2 text-center text-[11px] text-black/35">暂无子字段</div>}
            {fields.map((field, index) => (
              <TslParamForm
                key={index}
                compact
                title={`子字段 ${index + 1}`}
                value={field}
                onChange={(next) => patch({
                  fields: fields.map((item, i) => (i === index ? next : item)),
                })}
                onRemove={() => patch({ fields: fields.filter((_, i) => i !== index) })}
              />
            ))}
          </div>
        </section>
      )}
    </div>
  );
}

interface TslParamCollectionProps {
  title: string;
  items: TslParam[];
  onChange: (items: TslParam[]) => void;
  addLabel: string;
}

function TslParamCollection({ title, items, onChange, addLabel }: TslParamCollectionProps) {
  return (
    <section className="space-y-2">
      <div className="flex items-center justify-between">
        <div className="font-medium text-black/75">{title}</div>
        <Button
          variant="link"
          size="xs"
          icon={<Plus className="h-3 w-3" />}
          onClick={() => onChange([...items, { code: '', name: '', data_type: 'float' }])}
        >
          {addLabel}
        </Button>
      </div>
      {items.length === 0 && (
        <div className="rounded-lg border border-dashed border-[#d9d9d9] bg-[#fafbfc] py-5 text-center text-[11px] text-black/35">
          暂无参数
        </div>
      )}
      {items.map((item, index) => (
        <TslParamForm
          key={index}
          compact
          title={`参数 ${index + 1}`}
          value={item}
          onChange={(next) => onChange(items.map((current, i) => (i === index ? next : current)))}
          onRemove={() => onChange(items.filter((_, i) => i !== index))}
        />
      ))}
    </section>
  );
}

interface TslWorkbenchProps {
  editing: boolean;
  product: {
    code: string;
    name: string;
    pluginId: string;
  };
  plugins: Array<{ id: string; name: string }>;
  properties: TslParam[];
  events: TslEvent[];
  services: TslService[];
  error: string;
  saving: boolean;
  onProductChange: (patch: Partial<{ code: string; name: string; pluginId: string }>) => void;
  onPropertiesChange: (items: TslParam[]) => void;
  onEventsChange: (items: TslEvent[]) => void;
  onServicesChange: (items: TslService[]) => void;
  onImport: () => void;
  onExport: () => void;
  onCancel: () => void;
}

const SECTION_META: Record<WorkbenchSection, { label: string; addLabel: string; icon: typeof Box }> = {
  properties: { label: '属性', addLabel: '添加属性', icon: Box },
  events: { label: '事件', addLabel: '添加事件', icon: Zap },
  services: { label: '服务', addLabel: '添加服务', icon: Settings2 },
};

export function TslWorkbench({
  editing,
  product,
  plugins,
  properties,
  events,
  services,
  error,
  saving,
  onProductChange,
  onPropertiesChange,
  onEventsChange,
  onServicesChange,
  onImport,
  onExport,
  onCancel,
}: TslWorkbenchProps) {
  const [section, setSection] = useState<WorkbenchSection>('properties');
  const [selectedIndex, setSelectedIndex] = useState(0);

  const items: WorkbenchItem[] = section === 'properties' ? properties : section === 'events' ? events : services;
  const safeIndex = items.length === 0 ? -1 : Math.min(selectedIndex, items.length - 1);
  const selectedItem = safeIndex >= 0 ? items[safeIndex] : null;
  const meta = SECTION_META[section];

  const switchSection = (next: WorkbenchSection) => {
    setSection(next);
    setSelectedIndex(0);
  };

  const addItem = () => {
    if (section === 'properties') {
      onPropertiesChange([...properties, { code: '', name: '', data_type: 'float', access: 'r' }]);
    } else if (section === 'events') {
      onEventsChange([...events, { code: '', name: '', level: 'WARN', output_params: [] }]);
    } else {
      onServicesChange([...services, { code: '', name: '', call_type: 'async', input_params: [], output_params: [] }]);
    }
    setSelectedIndex(items.length);
  };

  const removeSelected = () => {
    if (safeIndex < 0) return;
    if (section === 'properties') onPropertiesChange(properties.filter((_, i) => i !== safeIndex));
    if (section === 'events') onEventsChange(events.filter((_, i) => i !== safeIndex));
    if (section === 'services') onServicesChange(services.filter((_, i) => i !== safeIndex));
    setSelectedIndex(Math.max(0, safeIndex - 1));
  };

  const updateProperty = (next: TslParam) => {
    onPropertiesChange(properties.map((item, i) => (i === safeIndex ? next : item)));
  };
  const updateEvent = (next: TslEvent) => {
    onEventsChange(events.map((item, i) => (i === safeIndex ? next : item)));
  };
  const updateService = (next: TslService) => {
    onServicesChange(services.map((item, i) => (i === safeIndex ? next : item)));
  };

  const itemType = (item: WorkbenchItem) => {
    if (section === 'properties') return (item as TslParam).data_type;
    if (section === 'events') return (item as TslEvent).level;
    return (item as TslService).call_type;
  };

  return (
    <div className="space-y-3 text-xs">
      <div className="rounded-xl border border-[#e7eaf0] bg-[#f8fafc] p-3">
        <div className="grid grid-cols-1 items-end gap-2 md:grid-cols-[minmax(0,1fr)_190px_180px_auto]">
          <Field label="产品名称" required>
            <input
              required
              className="ant-input h-9 w-full bg-white px-2.5"
              placeholder="可燃气体探测器"
              value={product.name}
              onChange={(e) => onProductChange({ name: e.target.value })}
            />
          </Field>
          <Field label="产品编码" required>
            <input
              required
              disabled={editing}
              className="ant-input h-9 w-full bg-white px-2.5 font-mono"
              placeholder="gas-sensor-v1"
              value={product.code}
              onChange={(e) => onProductChange({ code: e.target.value })}
            />
          </Field>
          <Field label="驱动插件">
            <select
              className="ant-input h-9 w-full bg-white px-2"
              value={product.pluginId}
              onChange={(e) => onProductChange({ pluginId: e.target.value })}
            >
              <option value="">不绑定</option>
              {plugins.map((plugin) => <option key={plugin.id} value={plugin.id}>{plugin.name}</option>)}
            </select>
          </Field>
          <div className="flex gap-1.5 pb-0.5">
            <Button variant="default" size="sm" icon={<Upload className="h-3.5 w-3.5" />} onClick={onImport}>导入</Button>
            <Button variant="default" size="sm" icon={<Download className="h-3.5 w-3.5" />} onClick={onExport}>导出</Button>
          </div>
        </div>
      </div>

      {error && (
        <div role="alert" className="rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-red-700">
          {error}
        </div>
      )}

      <div className="grid min-h-[480px] grid-cols-[210px_minmax(0,1fr)] overflow-hidden rounded-xl border border-[#e5e9f0] bg-white">
        <aside className="flex min-h-0 flex-col border-r border-[#eef0f4] bg-[#fafbfc] p-2.5">
          <div className="grid grid-cols-3 gap-1 rounded-lg bg-[#eef1f5] p-1">
            {(Object.keys(SECTION_META) as WorkbenchSection[]).map((key) => {
              const sectionMeta = SECTION_META[key];
              const Icon = sectionMeta.icon;
              const count = key === 'properties' ? properties.length : key === 'events' ? events.length : services.length;
              return (
                <button
                  key={key}
                  type="button"
                  onClick={() => switchSection(key)}
                  className={`rounded-md px-1 py-1.5 text-[11px] transition-colors ${
                    section === key
                      ? 'bg-white font-semibold text-[var(--brand-primary)] shadow-sm'
                      : 'text-black/55 hover:text-black/80'
                  }`}
                >
                  <Icon className="mx-auto mb-0.5 h-3.5 w-3.5" />
                  {sectionMeta.label} {count}
                </button>
              );
            })}
          </div>

          <div className="mb-1.5 mt-3 flex items-center justify-between px-1">
            <span className="font-medium text-black/65">{meta.label}列表</span>
            <Button variant="link" size="xs" icon={<Plus className="h-3 w-3" />} onClick={addItem}>
              添加
            </Button>
          </div>

          <div className="min-h-0 flex-1 space-y-1 overflow-y-auto">
            {items.length === 0 && (
              <div className="px-2 py-8 text-center text-[11px] text-black/35">暂无{meta.label}定义</div>
            )}
            {items.map((item, index) => (
              <button
                key={index}
                type="button"
                onClick={() => setSelectedIndex(index)}
                className={`w-full rounded-lg border px-2.5 py-2 text-left transition-colors ${
                  index === safeIndex
                    ? 'border-[var(--brand-primary-border)] bg-[var(--brand-primary-soft)]'
                    : 'border-transparent hover:border-[#e5e9f0] hover:bg-white'
                }`}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className={`truncate font-medium ${index === safeIndex ? 'text-[var(--brand-primary)]' : 'text-black/75'}`}>
                    {item.name || '未命名'}
                  </span>
                  <span className="shrink-0 rounded bg-black/5 px-1.5 py-0.5 font-mono text-[9px] text-black/45">
                    {itemType(item)}
                  </span>
                </div>
                <div className="mt-0.5 truncate font-mono text-[10px] text-black/40">{item.code || '未填写编码'}</div>
              </button>
            ))}
          </div>
        </aside>

        <section className="flex min-h-0 flex-col">
          <div className="flex items-center justify-between gap-3 border-b border-[#eef0f4] px-4 py-3">
            <div className="min-w-0">
              <div className="text-sm font-semibold text-black/85">
                {selectedItem ? `编辑${meta.label}` : `${meta.label}详情`}
              </div>
              <div className="mt-0.5 truncate font-mono text-[11px] text-black/40">
                {selectedItem?.code || `请从左侧选择或新建${meta.label}`}
              </div>
            </div>
            {selectedItem && (
              <Button variant="link-danger" size="xs" icon={<Trash2 className="h-3 w-3" />} onClick={removeSelected}>
                删除{meta.label}
              </Button>
            )}
          </div>

          <div className="min-h-0 flex-1 overflow-y-auto p-4">
            {!selectedItem && (
              <div className="flex h-full min-h-[340px] flex-col items-center justify-center text-center">
                <Box className="mb-3 h-9 w-9 text-black/15" />
                <div className="font-medium text-black/55">还没有{meta.label}</div>
                <div className="mt-1 text-[11px] text-black/35">新建后在这里编辑完整定义</div>
                <Button variant="default" size="sm" className="mt-4" icon={<Plus className="h-3.5 w-3.5" />} onClick={addItem}>
                  {meta.addLabel}
                </Button>
              </div>
            )}

            {section === 'properties' && selectedItem && (
              <TslParamForm
                value={selectedItem as TslParam}
                onChange={updateProperty}
                showAccess
              />
            )}

            {section === 'events' && selectedItem && (
              <div className="space-y-4">
                <div className="grid grid-cols-2 gap-3">
                  <Field label="事件编码" required>
                    <input
                      className="ant-input h-9 w-full px-2.5 font-mono"
                      placeholder="high_temp_alarm"
                      value={(selectedItem as TslEvent).code}
                      onChange={(e) => updateEvent({ ...(selectedItem as TslEvent), code: e.target.value })}
                    />
                  </Field>
                  <Field label="事件名称" required>
                    <input
                      className="ant-input h-9 w-full px-2.5"
                      placeholder="高温告警"
                      value={(selectedItem as TslEvent).name}
                      onChange={(e) => updateEvent({ ...(selectedItem as TslEvent), name: e.target.value })}
                    />
                  </Field>
                  <Field label="事件级别">
                    <select
                      className="ant-input h-9 w-full px-2"
                      value={(selectedItem as TslEvent).level}
                      onChange={(e) => updateEvent({ ...(selectedItem as TslEvent), level: e.target.value })}
                    >
                      <option value="INFO">INFO</option>
                      <option value="WARN">WARN</option>
                      <option value="ERROR">ERROR</option>
                    </select>
                  </Field>
                  <Field label="描述">
                    <input
                      className="ant-input h-9 w-full px-2.5"
                      placeholder="说明事件触发场景"
                      value={(selectedItem as TslEvent).description ?? ''}
                      onChange={(e) => updateEvent({ ...(selectedItem as TslEvent), description: e.target.value })}
                    />
                  </Field>
                </div>
                <TslParamCollection
                  title="输出参数"
                  items={(selectedItem as TslEvent).output_params ?? []}
                  onChange={(output_params) => updateEvent({ ...(selectedItem as TslEvent), output_params })}
                  addLabel="添加输出参数"
                />
              </div>
            )}

            {section === 'services' && selectedItem && (
              <div className="space-y-4">
                <div className="grid grid-cols-2 gap-3">
                  <Field label="服务编码" required>
                    <input
                      className="ant-input h-9 w-full px-2.5 font-mono"
                      placeholder="set_interval"
                      value={(selectedItem as TslService).code}
                      onChange={(e) => updateService({ ...(selectedItem as TslService), code: e.target.value })}
                    />
                  </Field>
                  <Field label="服务名称" required>
                    <input
                      className="ant-input h-9 w-full px-2.5"
                      placeholder="设置上报周期"
                      value={(selectedItem as TslService).name}
                      onChange={(e) => updateService({ ...(selectedItem as TslService), name: e.target.value })}
                    />
                  </Field>
                  <Field label="调用方式">
                    <select
                      className="ant-input h-9 w-full px-2"
                      value={(selectedItem as TslService).call_type}
                      onChange={(e) => updateService({ ...(selectedItem as TslService), call_type: e.target.value })}
                    >
                      <option value="sync">同步 sync</option>
                      <option value="async">异步 async</option>
                    </select>
                  </Field>
                  <Field label="描述">
                    <input
                      className="ant-input h-9 w-full px-2.5"
                      placeholder="说明服务用途"
                      value={(selectedItem as TslService).description ?? ''}
                      onChange={(e) => updateService({ ...(selectedItem as TslService), description: e.target.value })}
                    />
                  </Field>
                </div>
                <div className="grid gap-3 xl:grid-cols-2">
                  <TslParamCollection
                    title="输入参数"
                    items={(selectedItem as TslService).input_params ?? []}
                    onChange={(input_params) => updateService({ ...(selectedItem as TslService), input_params })}
                    addLabel="添加输入参数"
                  />
                  <TslParamCollection
                    title="输出参数"
                    items={(selectedItem as TslService).output_params ?? []}
                    onChange={(output_params) => updateService({ ...(selectedItem as TslService), output_params })}
                    addLabel="添加输出参数"
                  />
                </div>
              </div>
            )}
          </div>
        </section>
      </div>

      <div className="flex items-center justify-between border-t border-[#eef0f4] pt-3">
        <span className="text-[11px] text-black/45">
          属性 {properties.length} · 事件 {events.length} · 服务 {services.length}
        </span>
        <div className="flex gap-2">
          <Button variant="default" size="md" onClick={onCancel}>取消</Button>
          <Button type="submit" variant="primary" size="md" loading={saving}>保存物模型</Button>
        </div>n      </div>
    </div>
  );
}