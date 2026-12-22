import React, { useCallback, useEffect, useState } from 'react';
import { Plus, ShieldBan, Trash2 } from 'lucide-react';
import { ModalDialog } from '../ModalDialog';
import { Button } from './Button';
import { StatusTag } from './StatusTag';
import { useApp } from '../../context/AppContext';
import { apiClient } from '../../lib/apiClient';

export type DenySubjectType = 'ROLE' | 'POSITION' | 'USER';
type DenyRuleType = 'ROW_SCOPE' | 'FIELD' | 'CONDITION';

interface DenyRuleItem {
  id: string;
  tenant_id: string;
  subject_type: DenySubjectType;
  subject_id: string;
  module_key: string;
  rule_type: DenyRuleType;
  target_spec: {
    exclude_tenant_ids?: string[];
    exclude_dept_ids?: string[];
    fields?: Record<string, string>;
    expr?: string;
  };
  reason: string | null;
  expires_at: string | null;
  is_enabled: boolean;
}

interface DataDenyModalProps {
  open: boolean;
  onClose: () => void;
  subjectType: DenySubjectType;
  subjectId: string;
  subjectName: string;
  tenantId: string;
}

const SUBJECT_LABEL: Record<DenySubjectType, string> = {
  ROLE: '角色',
  POSITION: '岗位',
  USER: '用户',
};

const RULE_TYPE_LABEL: Record<DenyRuleType, string> = {
  ROW_SCOPE: '排除行（单位/部门）',
  FIELD: '字段隐藏 / 脱敏',
  CONDITION: '条件行过滤',
};

export const DataDenyModal: React.FC<DataDenyModalProps> = ({
  open,
  onClose,
  subjectType,
  subjectId,
  subjectName,
  tenantId,
}) => {
  const { allTenants, notifySuccess } = useApp();
  const [rules, setRules] = useState<DenyRuleItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);

  const [moduleKey, setModuleKey] = useState('*');
  const [ruleType, setRuleType] = useState<DenyRuleType>('ROW_SCOPE');
  const [excludeTenantIds, setExcludeTenantIds] = useState<string[]>([]);
  const [fieldName, setFieldName] = useState('');
  const [fieldAction, setFieldAction] = useState<'HIDDEN' | 'MASKED' | 'READ_ONLY'>('HIDDEN');
  const [condExpr, setCondExpr] = useState('');
  const [reason, setReason] = useState('');
  const [expiresDate, setExpiresDate] = useState('');

  const loadRules = useCallback(async () => {
    if (!open || !subjectId) return;
    setLoading(true);
    try {
      const res = await apiClient.get<DenyRuleItem[]>(
        `/iam-api/api/v1/governance/deny-rules?subject_type=${subjectType}&subject_id=${encodeURIComponent(subjectId)}`,
        { dedupe: false }
      );
      setRules(res.data || []);
    } finally {
      setLoading(false);
    }
  }, [open, subjectId, subjectType]);

  useEffect(() => {
    void loadRules();
  }, [loadRules]);

  const handleAddRule = async (e: React.FormEvent) => {
    e.preventDefault();
    let targetSpec: Record<string, unknown> = {};
    if (ruleType === 'ROW_SCOPE') {
      if (excludeTenantIds.length === 0) return;
      targetSpec = { exclude_tenant_ids: excludeTenantIds };
    } else if (ruleType === 'FIELD') {
      if (!fieldName.trim()) return;
      targetSpec = { fields: { [fieldName.trim()]: fieldAction } };
    } else {
      if (!condExpr.trim()) return;
      targetSpec = { expr: condExpr.trim() };
    }
    setSaving(true);
    try {
      await apiClient.post('/iam-api/api/v1/governance/deny-rules', {
        tenant_id: tenantId,
        subject_type: subjectType,
        subject_id: subjectId,
        module_key: moduleKey.trim() || '*',
        rule_type: ruleType,
        target_spec: targetSpec,
        reason: reason.trim() || undefined,
        expires_at: expiresDate ? `${expiresDate}T23:59:59Z` : undefined,
      });
      setExcludeTenantIds([]);
      setFieldName('');
      setCondExpr('');
      setReason('');
      setExpiresDate('');
      notifySuccess('已添加数据限制规则（显式拒绝优先，已即时刷新权限版本号）');
      void loadRules();
    } finally {
      setSaving(false);
    }
  };

  const handleDelete = async (ruleId: string) => {
    await apiClient.delete(`/iam-api/api/v1/governance/deny-rules/${ruleId}`);
    notifySuccess('已移除该数据限制规则');
    void loadRules();
  };

  const toggleTenant = (id: string) => {
    setExcludeTenantIds((prev) =>
      prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]
    );
  };

  const describeSpec = (r: DenyRuleItem) => {
    if (r.rule_type === 'ROW_SCOPE') {
      const names = (r.target_spec.exclude_tenant_ids || []).map(
        (id) => allTenants.find((t) => t.id === id)?.name || id
      );
      return names.length ? `禁止查看单位：${names.join('、')}` : '行级排除规则';
    }
    if (r.rule_type === 'FIELD') {
      const entries = Object.entries(r.target_spec.fields || {});
      return entries
        .map(
          ([k, v]) =>
            `${k} → ${v === 'HIDDEN' ? '隐藏' : v === 'MASKED' ? '脱敏' : '只读'}`
        )
        .join('；');
    }
    return `排除条件：${r.target_spec.expr || '-'}`;
  };

  return (
    <ModalDialog
      open={open}
      onClose={onClose}
      title={`数据限制（显式拒绝）— ${SUBJECT_LABEL[subjectType]}：${subjectName}`}
      subtitle="拒绝优先级永远高于允许：即使已有角色权限，命中的单位、字段或条件数据也将被强制拦截。"
    >
      <div className="space-y-4">
        <form
          onSubmit={handleAddRule}
          className="space-y-3 rounded-lg border border-[#f0f0f0] bg-[#fafbfc] p-3"
        >
          <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
            <div>
              <label className="tian-required mb-1 block text-xs font-medium text-black/75">
                限制类型
              </label>
              <select
                className="ant-input h-8.5 w-full px-2.5 text-xs"
                value={ruleType}
                onChange={(e) => setRuleType(e.target.value as DenyRuleType)}
              >
                <option value="ROW_SCOPE">排除行（禁止看某单位）</option>
                <option value="FIELD">字段隐藏 / 脱敏</option>
                <option value="CONDITION">条件行过滤</option>
              </select>
            </div>
            <div>
              <label className="mb-1 block text-xs font-medium text-black/75">
                适用模块（* 全局）
              </label>
              <input
                className="ant-input h-8.5 w-full px-2.5 font-mono text-xs"
                value={moduleKey}
                onChange={(e) => setModuleKey(e.target.value)}
                placeholder="* 或 forms / workflows"
              />
            </div>
          </div>

          {ruleType === 'ROW_SCOPE' && (
            <div>
              <label className="tian-required mb-1 block text-xs font-medium text-black/75">
                勾选禁止查看的单位
              </label>
              <div className="flex max-h-28 flex-wrap gap-1.5 overflow-y-auto rounded border border-[#e5e7eb] bg-white p-2">
                {allTenants.map((t) => {
                  const checked = excludeTenantIds.includes(t.id);
                  return (
                    <label
                      key={t.id}
                      className={`inline-flex cursor-pointer items-center gap-1 rounded border px-2 py-0.5 text-xs transition ${
                        checked
                          ? 'border-[#ff7875] bg-[#fff2f0] text-[#cf1322]'
                          : 'border-[#e5e7eb] text-black/70 hover:border-black/30'
                      }`}
                    >
                      <input
                        type="checkbox"
                        className="sr-only"
                        checked={checked}
                        onChange={() => toggleTenant(t.id)}
                      />
                      {t.name}
                    </label>
                  );
                })}
              </div>
            </div>
          )}

          {ruleType === 'FIELD' && (
            <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
              <div>
                <label className="tian-required mb-1 block text-xs font-medium text-black/75">
                  字段标识
                </label>
                <input
                  className="ant-input h-8.5 w-full px-2.5 font-mono text-xs"
                  value={fieldName}
                  onChange={(e) => setFieldName(e.target.value)}
                  placeholder="如 salary / phone / bank_account"
                />
              </div>
              <div>
                <label className="tian-required mb-1 block text-xs font-medium text-black/75">
                  限制策略
                </label>
                <select
                  className="ant-input h-8.5 w-full px-2.5 text-xs"
                  value={fieldAction}
                  onChange={(e) =>
                    setFieldAction(e.target.value as 'HIDDEN' | 'MASKED' | 'READ_ONLY')
                  }
                >
                  <option value="HIDDEN">完全隐藏</option>
                  <option value="MASKED">掩码脱敏 (***)</option>
                  <option value="READ_ONLY">禁止修改（只读）</option>
                </select>
              </div>
            </div>
          )}

          {ruleType === 'CONDITION' && (
            <div>
              <label className="tian-required mb-1 block text-xs font-medium text-black/75">
                排除条件表达式
              </label>
              <input
                className="ant-input h-8.5 w-full px-2.5 font-mono text-xs"
                value={condExpr}
                onChange={(e) => setCondExpr(e.target.value)}
                placeholder="如 amount > 100000 或 secret_level == 'HIGH'"
              />
            </div>
          )}

          <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
            <div>
              <label className="mb-1 block text-xs font-medium text-black/75">
                到期日期（可选）
              </label>
              <input
                type="date"
                className="ant-input h-8.5 w-full px-2.5 text-xs"
                value={expiresDate}
                onChange={(e) => setExpiresDate(e.target.value)}
              />
            </div>
            <div>
              <label className="mb-1 block text-xs font-medium text-black/75">限制原因</label>
              <input
                className="ant-input h-8.5 w-full px-2.5 text-xs"
                value={reason}
                onChange={(e) => setReason(e.target.value)}
                placeholder="如 涉密隔离 / 利益回避"
              />
            </div>
          </div>

          <div className="flex justify-end">
            <Button
              type="submit"
              variant="danger"
              size="sm"
              loading={saving}
              icon={<Plus className="h-3.5 w-3.5" />}
            >
              添加拒绝规则
            </Button>
          </div>
        </form>

        <div className="space-y-2">
          <div className="flex items-center gap-1.5 text-xs font-semibold text-black/75">
            <ShieldBan className="h-3.5 w-3.5 text-[#cf1322]" />
            已生效限制规则（{rules.length}）
          </div>
          {loading ? (
            <div className="py-6 text-center text-xs text-black/40">加载中…</div>
          ) : rules.length === 0 ? (
            <div className="rounded border border-dashed border-black/15 py-6 text-center text-xs text-black/40">
              当前暂无显式拒绝规则
            </div>
          ) : (
            <div className="max-h-56 space-y-2 overflow-y-auto">
              {rules.map((r) => (
                <div
                  key={r.id}
                  className="flex items-start justify-between gap-2 rounded-md border border-[#ffccc7] bg-[#fff2f0]/40 px-3 py-2 text-xs"
                >
                  <div className="space-y-0.5">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <StatusTag tone="red">{RULE_TYPE_LABEL[r.rule_type]}</StatusTag>
                      <StatusTag mono tone="default">模块: {r.module_key}</StatusTag>
                      {r.expires_at && (
                        <StatusTag tone="orange">
                          至 {r.expires_at.slice(0, 10)}
                        </StatusTag>
                      )}
                    </div>
                    <div className="font-medium text-black/82">{describeSpec(r)}</div>
                    {r.reason && <div className="text-[11px] text-black/50">原因：{r.reason}</div>}
                  </div>
                  <Button
                    variant="link-danger"
                    size="xs"
                    icon={<Trash2 className="h-3.5 w-3.5" />}
                    onClick={() => void handleDelete(r.id)}
                  >
                    删除
                  </Button>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    </ModalDialog>
  );
};
