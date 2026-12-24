export type TslDataType = 'float' | 'int' | 'bool' | 'string' | 'enum' | 'struct';

export interface TslEnumSpec {
  value: string | number;
  name: string;
  label?: string;
  description?: string;
}

export interface TslParam {
  code: string;
  name: string;
  data_type: TslDataType;
  unit?: string;
  access?: string;
  min?: string | number;
  max?: string | number;
  step?: string | number;
  required?: boolean;
  description?: string;
  enum_specs?: TslEnumSpec[];
  fields?: TslParam[];
}

export interface TslEvent {
  code: string;
  name: string;
  level: string;
  description?: string;
  output_params?: TslParam[];
}

export interface TslService {
  code: string;
  name: string;
  call_type: string;
  description?: string;
  input_params?: TslParam[];
  output_params?: TslParam[];
}

export interface TslSchema {
  properties: TslParam[];
  events: TslEvent[];
  services: TslService[];
}

const DATA_TYPES = new Set<TslDataType>(['float', 'int', 'bool', 'string', 'enum', 'struct']);
const EVENT_LEVELS = new Set(['INFO', 'WARN', 'ERROR']);
const CALL_TYPES = new Set(['sync', 'async']);
const ACCESS_MODES = new Set(['r', 'rw', 'w']);

type UnknownRecord = Record<string, unknown>;

function isRecord(value: unknown): value is UnknownRecord {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function fail(path: string, message: string): never {
  throw new Error(`TSL 校验失败：${path} ${message}`);
}

function asText(value: unknown): string {
  if (typeof value === 'string') return value.trim();
  if (typeof value === 'number' && Number.isFinite(value)) return String(value);
  return '';
}

function optionalText(value: unknown): string | undefined {
  const text = asText(value);
  return text || undefined;
}

function optionalScalar(value: unknown, path: string): string | number | undefined {
  if (value === undefined || value === null || value === '') return undefined;
  if (typeof value === 'number' && Number.isFinite(value)) return value;
  if (typeof value === 'string') return value.trim() || undefined;
  return fail(path, '必须是数字或字符串');
}

function readArray(source: UnknownRecord, key: string, path: string): unknown[] {
  const value = source[key];
  if (value === undefined || value === null) return [];
  if (!Array.isArray(value)) fail(path, '必须是数组');
  return value;
}

function normalizeEnumSpec(raw: unknown, path: string): TslEnumSpec | null {
  if (!isRecord(raw)) fail(path, '必须是对象');
  const rawValue = raw.value;
  const value = asText(rawValue);
  const name = asText(raw.name ?? raw.label);
  if (!value && !name) return null;
  if (!value) fail(`${path}.value`, '不能为空');
  if (!name) fail(`${path}.name`, '不能为空');

  const spec: TslEnumSpec = {
    value: typeof rawValue === 'number' && Number.isFinite(rawValue) ? rawValue : value,
    name,
  };
  const description = optionalText(raw.description);
  if (description !== undefined) spec.description = description;
  return spec;
}

function normalizeParam(raw: unknown, path: string): TslParam | null {
  if (!isRecord(raw)) fail(path, '必须是对象');

  const code = asText(raw.code);
  const name = asText(raw.name);
  if (!code && !name) return null;
  if (!code) fail(`${path}.code`, '不能为空');
  if (!name) fail(`${path}.name`, '不能为空');

  const dataType = asText(raw.data_type).toLowerCase();
  if (!dataType) fail(`${path}.data_type`, '不能为空');
  if (!DATA_TYPES.has(dataType as TslDataType)) {
    fail(`${path}.data_type`, `不支持：${dataType}`);
  }

  const param: TslParam = { code, name, data_type: dataType as TslDataType };
  const unit = optionalText(raw.unit);
  const description = optionalText(raw.description);
  if (unit !== undefined) param.unit = unit;
  if (description !== undefined) param.description = description;

  if (raw.access !== undefined && raw.access !== null && raw.access !== '') {
    const access = asText(raw.access).toLowerCase();
    if (!ACCESS_MODES.has(access)) fail(`${path}.access`, `不支持：${access}`);
    param.access = access;
  }

  const min = optionalScalar(raw.min, `${path}.min`);
  const max = optionalScalar(raw.max, `${path}.max`);
  const step = optionalScalar(raw.step, `${path}.step`);
  if (min !== undefined) param.min = min;
  if (max !== undefined) param.max = max;
  if (step !== undefined) param.step = step;

  if (raw.required !== undefined && raw.required !== null) {
    if (typeof raw.required !== 'boolean') fail(`${path}.required`, '必须是布尔值');
    param.required = raw.required;
  }

  if (raw.enum_specs !== undefined && raw.enum_specs !== null) {
    if (!Array.isArray(raw.enum_specs)) fail(`${path}.enum_specs`, '必须是数组');
    const enumSpecs = raw.enum_specs
      .map((item, index) => normalizeEnumSpec(item, `${path}.enum_specs[${index}]`))
      .filter((item): item is TslEnumSpec => item !== null);
    param.enum_specs = enumSpecs;
  }

  if (raw.fields !== undefined && raw.fields !== null) {
    if (!Array.isArray(raw.fields)) fail(`${path}.fields`, '必须是数组');
    param.fields = raw.fields
      .map((item, index) => normalizeParam(item, `${path}.fields[${index}]`))
      .filter((item): item is TslParam => item !== null);
  }

  return param;
}

function normalizeParams(raw: unknown, path: string): TslParam[] {
  if (!Array.isArray(raw)) fail(path, '必须是数组');
  return raw
    .map((item, index) => normalizeParam(item, `${path}[${index}]`))
    .filter((item): item is TslParam => item !== null);
}

function normalizeEvent(raw: unknown, path: string): TslEvent | null {
  if (!isRecord(raw)) fail(path, '必须是对象');
  const code = asText(raw.code);
  const name = asText(raw.name);
  if (!code && !name) return null;
  if (!code) fail(`${path}.code`, '不能为空');
  if (!name) fail(`${path}.name`, '不能为空');

  const level = asText(raw.level).toUpperCase() || 'WARN';
  if (!EVENT_LEVELS.has(level)) fail(`${path}.level`, `不支持：${level}`);

  const event: TslEvent = {
    code,
    name,
    level,
    output_params: normalizeParams(raw.output_params ?? [], `${path}.output_params`),
  };
  const description = optionalText(raw.description);
  if (description !== undefined) event.description = description;
  return event;
}

function normalizeService(raw: unknown, path: string): TslService | null {
  if (!isRecord(raw)) fail(path, '必须是对象');
  const code = asText(raw.code);
  const name = asText(raw.name);
  if (!code && !name) return null;
  if (!code) fail(`${path}.code`, '不能为空');
  if (!name) fail(`${path}.name`, '不能为空');

  const callType = asText(raw.call_type).toLowerCase() || 'async';
  if (!CALL_TYPES.has(callType)) fail(`${path}.call_type`, `不支持：${callType}`);

  const service: TslService = {
    code,
    name,
    call_type: callType,
    input_params: normalizeParams(raw.input_params ?? [], `${path}.input_params`),
    output_params: normalizeParams(raw.output_params ?? [], `${path}.output_params`),
  };
  const description = optionalText(raw.description);
  if (description !== undefined) service.description = description;
  return service;
}

export function normalizeTslSchema(input: unknown): TslSchema {
  if (!isRecord(input)) fail('TSL', '必须是 JSON 对象');

  const properties = readArray(input, 'properties', 'properties')
    .map((item, index) => normalizeParam(item, `properties[${index}]`))
    .filter((item): item is TslParam => item !== null);
  const events = readArray(input, 'events', 'events')
    .map((item, index) => normalizeEvent(item, `events[${index}]`))
    .filter((item): item is TslEvent => item !== null);
  const services = readArray(input, 'services', 'services')
    .map((item, index) => normalizeService(item, `services[${index}]`))
    .filter((item): item is TslService => item !== null);

  return { properties, events, services };
}

export function parseTslSchemaJson(text: string): TslSchema {
  let parsed: unknown;
  try {
    parsed = JSON.parse(text);
  } catch (error) {
    const detail = error instanceof Error ? error.message : '未知错误';
    throw new Error(`TSL JSON 格式错误：${detail}`);
  }
  return normalizeTslSchema(parsed);
}

export function serializeTslSchema(input: unknown): string {
  return JSON.stringify(normalizeTslSchema(input), null, 2);
}