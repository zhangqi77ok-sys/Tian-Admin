import { Plus } from 'lucide-react';
import { Button } from '../ui/Button';
import type { TslDataType, TslParam } from '../../lib/tsl';

const DATA_TYPES: Array<{ value: TslDataType; label: string }> = [
  { value: 'float', label: 'float' },
  { value: 'int', label: 'int' },
  { value: 'bool', label: 'bool' },
  { value: 'string', label: 'string' },
  { value: 'enum', label: 'enum' },
  { value: 'struct', label: 'struct' },
];

interface TslParamEditorProps {
  value: TslParam;
  onChange: (next: TslParam) => void;
  onRemove: () => void;
  showAccess?: boolean;
  depth?: number;
}

function TslParamEditor({
  value,
  onChange,
  onRemove,
  showAccess = false,
  depth = 0,
}: TslParamEditorProps) {
  const patch = (next: Partial<TslParam>) => onChange({ ...value, ...next });
  const enumSpecs = value.enum_specs ?? [];

  return (
    <div
      className={`space-y-2 rounded-md border p-2 ${
        depth > 0 ? 'border-[#e7e9ee] bg-white' : 'border-[#dfe4ec] bg-[#fafbfc]'
      }`}
    >
      <div className="flex flex-wrap items-center gap-1.5">
        <input
          aria-label="参数编码"
          className="ant-input h-8 w-28 px-1.5 font-mono"
          placeholder="编码"
          value={value.code}
          onChange={(e) => patch({ code: e.target.value })}
        />
        <input
          aria-label="参数名称"
          className="ant-input h-8 w-32 px-1.5"
          placeholder="名称"
          value={value.name}
          onChange={(e) => patch({ name: e.target.value })}
        />
        <select
          aria-label="数据类型"
          className="ant-input h-8 w-24 px-1"
          value={value.data_type}
          onChange={(e) => patch({ data_type: e.target.value as TslDataType })}
        >
          {DATA_TYPES.map((item) => (
            <option key={item.value} value={item.value}>{item.label}</option>
          ))}
        </select>
        <input
          aria-label="单位"
          className="ant-input h-8 w-20 px-1.5"
          placeholder="单位"
          value={value.unit ?? ''}
          onChange={(e) => patch({ unit: e.target.value })}
        />
        {showAccess && (
          <select
            aria-label="读写权限"
            className="ant-input h-8 w-20 px-1"
            value={value.access ?? 'r'}
            onChange={(e) => patch({ access: e.target.value })}
          >
            <option value="r">只读</option>
            <option value="rw">读写</option>
            <option value="w">只写</option>
          </select>
        )}
        <label className="inline-flex h-8 items-center gap-1 text-[11px] text-black/65" title="是否必填">
          <input
            type="checkbox"
            checked={value.required ?? false}
            onChange={(e) => patch({ required: e.target.checked })}
          />
          必填
        </label>
        <Button variant="link-danger" size="xs" className="ml-auto" onClick={onRemove}>删</Button>
      </div>

      <div className="flex flex-wrap items-center gap-1.5">
        {(value.data_type === 'int' || value.data_type === 'float') && (
          <>
            <input
              aria-label="最小值"
              className="ant-input h-8 w-24 px-1.5 font-mono"
              placeholder="最小值"
              value={value.min ?? ''}
              onChange={(e) => patch({ min: e.target.value })}
            />
            <input
              aria-label="最大值"
              className="ant-input h-8 w-24 px-1.5 font-mono"
              placeholder="最大值"
              value={value.max ?? ''}
              onChange={(e) => patch({ max: e.target.value })}
            />
            <input
              aria-label="步长"
              className="ant-input h-8 w-24 px-1.5 font-mono"
              placeholder="步长"
              value={value.step ?? ''}
              onChange={(e) => patch({ step: e.target.value })}
            />
          </>
        )}
        <input
          aria-label="参数描述"
          className="ant-input h-8 min-w-44 flex-1 px-1.5"
          placeholder="描述（可选）"
          value={value.description ?? ''}
          onChange={(e) => patch({ description: e.target.value })}
        />
      </div>

      {value.data_type === 'enum' && (
        <div className="ml-3 space-y-1.5 border-l-2 border-[#f0dfcf] pl-3">
          <div className="flex items-center justify-between">
            <span className="text-[11px] font-medium text-black/60">枚举值（enum_specs）</span>
            <Button
              variant="link"
              size="xs"
              icon={<Plus className="h-3 w-3" />}
              onClick={() => patch({ enum_specs: [...enumSpecs, { value: '', name: '' }] })}
            >
              添加枚举
            </Button>
          </div>
          {enumSpecs.map((spec, index) => (
            <div key={index} className="flex flex-wrap items-center gap-1.5">
              <input
                aria-label="枚举值"
                className="ant-input h-8 w-24 px-1.5 font-mono"
                placeholder="枚举值"
                value={spec.value}
                onChange={(e) => patch({
                  enum_specs: enumSpecs.map((item, i) => (
                    i === index ? { ...item, value: e.target.value } : item
                  )),
                })}
              />
              <input
                aria-label="枚举名称"
                className="ant-input h-8 w-32 px-1.5"
                placeholder="显示名称"
                value={spec.name}
                onChange={(e) => patch({
                  enum_specs: enumSpecs.map((item, i) => (
                    i === index ? { ...item, name: e.target.value } : item
                  )),
                })}
              />
              <input
                aria-label="枚举描述"
                className="ant-input h-8 min-w-36 flex-1 px-1.5"
                placeholder="描述（可选）"
                value={spec.description ?? ''}
                onChange={(e) => patch({
                  enum_specs: enumSpecs.map((item, i) => (
                    i === index ? { ...item, description: e.target.value } : item
                  )),
                })}
              />
              <Button
                variant="link-danger"
                size="xs"
                onClick={() => patch({ enum_specs: enumSpecs.filter((_, i) => i !== index) })}
              >
                删
              </Button>
            </div>
          ))}
        </div>
      )}

      {value.data_type === 'struct' && (
        <div className="ml-3 border-l-2 border-[#d8e4f2] pl-3">
          <TslParamListEditor
            title="子字段（fields）"
            items={value.fields ?? []}
            onChange={(fields) => patch({ fields })}
            addLabel="添加子字段"
            depth={depth + 1}
          />
        </div>
      )}
    </div>
  );
}

interface TslParamListEditorProps {
  title: string;
  items: TslParam[];
  onChange: (items: TslParam[]) => void;
  addLabel?: string;
  showAccess?: boolean;
  depth?: number;
}

export function TslParamListEditor({
  title,
  items,
  onChange,
  addLabel = '添加参数',
  showAccess = false,
  depth = 0,
}: TslParamListEditorProps) {
  return (
    <div className="space-y-2">
      <div className="flex items-center justify-between font-medium">
        <span>{title}</span>
        <Button
          variant="link"
          size="xs"
          icon={<Plus className="h-3 w-3" />}
          onClick={() => onChange([
            ...items,
            {
              code: '',
              name: '',
              data_type: 'float',
              ...(showAccess ? { access: 'r' } : {}),
            },
          ])}
        >
          {addLabel}
        </Button>
      </div>
      {items.length === 0 && <div className="py-1 text-[11px] text-black/35">暂无定义</div>}
      {items.map((item, index) => (
        <TslParamEditor
          key={index}
          value={item}
          showAccess={showAccess}
          depth={depth}
          onChange={(next) => onChange(items.map((current, i) => (i === index ? next : current)))}
          onRemove={() => onChange(items.filter((_, i) => i !== index))}
        />
      ))}
    </div>
  );
}