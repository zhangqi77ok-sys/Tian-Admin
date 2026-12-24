export type ApiActionMethod = 'GET' | 'POST' | 'PUT';

export interface ApiResponseMapping {
  sourcePath: string;
  targetFieldKey: string;
}

export interface FormApiActionConfig {
  enabled?: boolean;
  method: ApiActionMethod;
  url: string;
  bodyTemplate?: string;
  mappings: ApiResponseMapping[];
  successMessage?: string;
}

export interface ActionRuntimeContext {
  form: Record<string, unknown>;
  tenant?: { id?: string | null; root_id?: string | null };
  user?: { id?: string | null; username?: string | null };
}

const TEMPLATE_RE = /\{\{\s*([a-zA-Z0-9_.-]+)\s*\}\}/g;

/**
 * Safely extract a nested value from an object/array using dot-path syntax (e.g. "data.items.0.name").
 */
export function getByPath(data: unknown, path: string): unknown {
  const trimmed = path.trim();
  if (!trimmed) return data;
  const parts = trimmed.split('.').filter(Boolean);
  let cur: unknown = data;
  for (const part of parts) {
    if (cur === null || cur === undefined) return undefined;
    if (Array.isArray(cur)) {
      const idx = Number(part);
      if (!Number.isInteger(idx) || idx < 0 || idx >= cur.length) return undefined;
      cur = cur[idx];
    } else if (typeof cur === 'object') {
      if (part === '__proto__' || part === 'constructor' || part === 'prototype') return undefined;
      cur = (cur as Record<string, unknown>)[part];
    } else {
      return undefined;
    }
  }
  return cur;
}

/**
 * Interpolate {{form.xxx}}, {{tenant.id}}, {{user.id}} inside URL or JSON body templates.
 */
export function interpolateTemplate(
  template: string,
  ctx: ActionRuntimeContext,
  options?: { encodeUrl?: boolean }
): string {
  return template.replace(TEMPLATE_RE, (_match, expr: string) => {
    const val = getByPath(ctx, expr);
    if (val === undefined || val === null) return '';
    const str = typeof val === 'object' ? JSON.stringify(val) : String(val);
    return options?.encodeUrl ? encodeURIComponent(str) : str;
  });
}

/**
 * Resolve a JSON body template into a parsed payload object after variable interpolation.
 */
export function buildActionBody(
  bodyTemplate: string | undefined,
  ctx: ActionRuntimeContext
): unknown | undefined {
  if (!bodyTemplate || !bodyTemplate.trim()) return undefined;
  const rendered = interpolateTemplate(bodyTemplate, ctx, { encodeUrl: false });
  return JSON.parse(rendered);
}

/**
 * Map API response fields back into form field key-value updates.
 */
export function applyResponseMappings(
  responseData: unknown,
  mappings: ApiResponseMapping[]
): Record<string, unknown> {
  const updates: Record<string, unknown> = {};
  for (const m of mappings) {
    const src = m.sourcePath.trim();
    const target = m.targetFieldKey.trim();
    if (!src || !target) continue;
    const val = getByPath(responseData, src);
    if (val !== undefined) {
      updates[target] = val;
    }
  }
  return updates;
}

/**
 * Validate that a form API URL is a safe relative internal gateway path (blocks SSRF / javascript:).
 */
export function isSafeInternalApiUrl(url: string): boolean {
  const trimmed = url.trim();
  if (!trimmed.startsWith('/')) return false;
  if (trimmed.startsWith('//') || trimmed.includes('..')) return false;
  return /^\/(iam-api|iot-api|ai-api|scheduler-api|form-v2-api|workflow-v2-api)\//.test(trimmed);
}
