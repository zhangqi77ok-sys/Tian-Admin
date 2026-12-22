import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  AlertTriangle,
  CheckCircle2,
  Edit3,
  FileCheck2,
  Plus,
  Trash2,
  XCircle,
} from 'lucide-react';
import { ModalDialog } from '../components/ModalDialog';
import { Button } from '../components/ui/Button';
import { FileUploadWidget, type UploadedFileItem } from '../components/ui/FileUploadWidget';
import { ProTable, type ProColumn } from '../components/ui/ProTable';
import { SearchCard } from '../components/ui/SearchCard';
import { StatusTag } from '../components/ui/StatusTag';
import { buildIndentedTenantOptions } from '../components/ui/TenantTree';
import { useApp } from '../context/AppContext';
import { apiClient } from '../lib/apiClient';
import type { TenantOut, UserOut } from '../types/api';

type CertStatus = 'valid' | 'expiring' | 'expired';

interface QualRecord {
  rowKey: string;
  userId: string;
  username: string;
  displayName: string;
  tenantId: string;
  tenantName: string;
  certKey: string;
  certNo: string;
  level: string;
  validUntilRaw: string;
  validUntilDate: string;
  status: CertStatus;
  daysLeft: number | null;
  attachments: UploadedFileItem[];
  rawMeta: Record<string, unknown>;
}

const PRESET_CERT_KEYS: { value: string; label: string }[] = [
  { value: 'safety_officer', label: '高级审核资质 (safety_officer)' },
  { value: 'grid_inspector', label: '属地核验资质 (grid_inspector)' },
  { value: 'auditor', label: '合规审计资质 (auditor)' },
  { value: 'approver_l3', label: '三级审批授权 (approver_l3)' },
];

const CERT_KEY_LABELS: Record<string, string> = {
  safety_officer: '高级审核资质',
  grid_inspector: '属地核验资质',
  auditor: '合规审计资质',
  approver_l3: '三级审批授权',
};

function computeStatus(validUntilRaw: string): { status: CertStatus; daysLeft: number | null; dateText: string } {
  if (!validUntilRaw) {
    return { status: 'valid', daysLeft: null, dateText: '长期有效' };
  }
  const ts = Date.parse(validUntilRaw);
  if (Number.isNaN(ts)) {
    return { status: 'valid', daysLeft: null, dateText: validUntilRaw };
  }
  const daysLeft = Math.ceil((ts - Date.now()) / (1000 * 60 * 60 * 24));
  const dateText = validUntilRaw.slice(0, 10);
  if (daysLeft < 0) {
    return { status: 'expired', daysLeft, dateText };
  }
  if (daysLeft <= 30) {
    return { status: 'expiring', daysLeft, dateText };
  }
  return { status: 'valid', daysLeft, dateText };
}

export const QualificationManagePage: React.FC = () => {
  const { notifySuccess } = useApp();
  const [users, setUsers] = useState<UserOut[]>([]);
  const [tenants, setTenants] = useState<TenantOut[]>([]);
  const [loading, setLoading] = useState(false);

  // Filters
  const [keyword, setKeyword] = useState('');
  const [tenantFilter, setTenantFilter] = useState('');
  const [statusFilter, setStatusFilter] = useState<'' | CertStatus>('');

  // Modal state
  const [modalOpen, setModalOpen] = useState(false);
  const [editing, setEditing] = useState<QualRecord | null>(null);
  const [formUserId, setFormUserId] = useState('');
  const [formCertKey, setFormCertKey] = useState('safety_officer');
  const [formCertNo, setFormCertNo] = useState('');
  const [formLevel, setFormLevel] = useState('L2');
  const [formValidUntil, setFormValidUntil] = useState('');
  const [formAttachments, setFormAttachments] = useState<UploadedFileItem[]>([]);
  const [saving, setSaving] = useState(false);

  const loadData = useCallback(async () => {
    setLoading(true);
    try {
      const [uRes, tRes] = await Promise.all([
        apiClient.get<UserOut[]>('/iam-api/api/v1/users', { operationName: 'GET /api/v1/users' }),
        apiClient.get<TenantOut[]>('/iam-api/api/v1/tenants', { operationName: 'GET /api/v1/tenants' }),
      ]);
      setUsers(uRes.data);
      setTenants(tRes.data);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  const tenantMap = useMemo(() => new Map(tenants.map((t) => [t.id, t.name])), [tenants]);
  const tenantOpts = useMemo(() => buildIndentedTenantOptions(tenants), [tenants]);

  const allRecords = useMemo<QualRecord[]>(() => {
    const rows: QualRecord[] = [];
    for (const u of users) {
      const certs = u.abac_certs || {};
      for (const [certKey, val] of Object.entries(certs)) {
        const meta = (val && typeof val === 'object' ? val : {}) as Record<string, unknown>;
        const validUntilRaw = typeof meta.valid_until === 'string' ? meta.valid_until : '';
        const { status, daysLeft, dateText } = computeStatus(validUntilRaw);
        rows.push({
          rowKey: `${u.id}::${certKey}`,
          userId: u.id,
          username: u.username,
          displayName: u.display_name,
          tenantId: u.tenant_id,
          tenantName: tenantMap.get(u.tenant_id) || u.tenant_id,
          certKey,
          certNo: typeof meta.cert_no === 'string' ? meta.cert_no : '-',
          level: typeof meta.level === 'string' ? meta.level : '-',
          validUntilRaw,
          validUntilDate: dateText,
          status,
          daysLeft,
          attachments: Array.isArray(meta.attachments) ? (meta.attachments as UploadedFileItem[]) : [],
          rawMeta: meta,
        });
      }
    }
    return rows.sort((a, b) => {
      const order: Record<CertStatus, number> = { expired: 0, expiring: 1, valid: 2 };
      if (order[a.status] !== order[b.status]) return order[a.status] - order[b.status];
      return a.displayName.localeCompare(b.displayName, 'zh-CN');
    });
  }, [users, tenantMap]);

  const filteredRecords = useMemo(() => {
    const kw = keyword.trim().toLowerCase();
    return allRecords.filter((r) => {
      if (kw) {
        const hay = `${r.displayName} ${r.username} ${r.certKey} ${CERT_KEY_LABELS[r.certKey] ?? ''} ${r.certNo}`.toLowerCase();
        if (!hay.includes(kw)) return false;
      }
      if (tenantFilter && r.tenantId !== tenantFilter) return false;
      if (statusFilter && r.status !== statusFilter) return false;
      return true;
    });
  }, [allRecords, keyword, tenantFilter, statusFilter]);

  const stats = useMemo(() => {
    const valid = allRecords.filter((r) => r.status === 'valid').length;
    const expiring = allRecords.filter((r) => r.status === 'expiring').length;
    const expired = allRecords.filter((r) => r.status === 'expired').length;
    return { total: allRecords.length, valid, expiring, expired };
  }, [allRecords]);

  const openCreateModal = () => {
    const defaultDate = new Date(Date.now() + 365 * 24 * 3600 * 1000).toISOString().slice(0, 10);
    setEditing(null);
    setFormUserId(users[0]?.id ?? '');
    setFormCertKey('safety_officer');
    setFormCertNo('');
    setFormLevel('L2');
    setFormValidUntil(defaultDate);
    setFormAttachments([]);
    setModalOpen(true);
  };

  const openEditModal = (rec: QualRecord) => {
    setEditing(rec);
    setFormUserId(rec.userId);
    setFormCertKey(rec.certKey);
    setFormCertNo(rec.certNo === '-' ? '' : rec.certNo);
    setFormLevel(rec.level === '-' ? 'L2' : rec.level);
    setFormValidUntil(rec.validUntilRaw ? rec.validUntilRaw.slice(0, 10) : '');
    setFormAttachments(rec.attachments || []);
    setModalOpen(true);
  };

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!formUserId || !formCertKey.trim() || !formValidUntil) return;
    setSaving(true);
    try {
      const payloadMeta: Record<string, unknown> = {
        ...(editing ? editing.rawMeta : {}),
        valid: true,
        valid_until: `${formValidUntil}T23:59:59Z`,
      };
      if (formCertNo.trim()) payloadMeta.cert_no = formCertNo.trim();
      if (formLevel.trim()) payloadMeta.level = formLevel.trim();
      payloadMeta.attachments = formAttachments;
      const res = await apiClient.put(
        `/iam-api/api/v1/users/${encodeURIComponent(formUserId)}/certs`,
        {
          abac_certs: { [formCertKey.trim()]: payloadMeta },
          merge: true,
        },
        { operationName: 'PUT /api/v1/users/{id}/certs' }
      );
      setModalOpen(false);
      notifySuccess(editing ? `已更新资质「${formCertKey.trim()}」` : `已新增资质「${formCertKey.trim()}」`, res.traceId);
      await loadData();
    } finally {
      setSaving(false);
    }
  };

  const handleDelete = async (rec: QualRecord) => {
    if (!window.confirm(`确定移除「${rec.displayName}」的资质「${rec.certKey}」吗？`)) return;
    const targetUser = users.find((u) => u.id === rec.userId);
    if (!targetUser) return;
    const nextCerts = { ...(targetUser.abac_certs || {}) };
    delete nextCerts[rec.certKey];
    const res = await apiClient.put(
      `/iam-api/api/v1/users/${encodeURIComponent(rec.userId)}/certs`,
      { abac_certs: nextCerts, merge: false },
      { operationName: 'PUT /api/v1/users/{id}/certs' }
    );
    notifySuccess(`已删除「${rec.displayName}」的资质「${rec.certKey}」`, res.traceId);
    await loadData();
  };

  const columns: ProColumn<QualRecord>[] = [
    {
      key: 'user',
      title: '所属用户',
      render: (r) => (
        <div>
          <div className="font-medium text-black/88">{r.displayName}</div>
          <div className="font-mono text-[11px] text-black/45">{r.username}</div>
        </div>
      ),
    },
    { key: 'tenant', title: '所属单位', render: (r) => <span className="text-xs text-black/70">{r.tenantName}</span> },
    {
      key: 'certKey',
      title: '资质类型 / 编码',
      render: (r) => (
        <div>
          <div className="text-xs font-medium text-black/85">{CERT_KEY_LABELS[r.certKey] || r.certKey}</div>
          <div className="font-mono text-[11px] text-black/45">{r.certKey}</div>
        </div>
      ),
    },
    { key: 'certNo', title: '证书编号', render: (r) => <span className="font-mono text-xs">{r.certNo}</span> },
    { key: 'level', title: '等级', render: (r) => (r.level === '-' ? '-' : <StatusTag tone="blue">{r.level}</StatusTag>) },
    {
      key: 'validUntil',
      title: '有效期至',
      render: (r) => (
        <div>
          <div className="font-mono text-xs">{r.validUntilDate}</div>
          {r.daysLeft !== null && (
            <div className={`text-[11px] ${r.daysLeft < 0 ? 'text-red-500' : r.daysLeft <= 30 ? 'text-amber-600' : 'text-black/40'}`}>
              {r.daysLeft < 0 ? `已逾期 ${Math.abs(r.daysLeft)} 天` : `剩余 ${r.daysLeft} 天`}
            </div>
          )}
        </div>
      ),
    },
    {
      key: 'status',
      title: '状态',
      render: (r) =>
        r.status === 'valid' ? (
          <StatusTag tone="green">有效</StatusTag>
        ) : r.status === 'expiring' ? (
          <StatusTag tone="orange">即将过期</StatusTag>
        ) : (
          <StatusTag tone="red">已过期</StatusTag>
        ),
    },
    {
      key: 'attachments',
      title: '证书附件',
      render: (r) =>
        r.attachments.length === 0 ? (
          <span className="text-[11px] text-black/35">未上传</span>
        ) : (
          <div className="flex items-center gap-1">
            {r.attachments.slice(0, 2).map((att) => (
              <a key={att.id} href={att.url} target="_blank" rel="noreferrer" title={att.original_name}>
                {att.content_type?.startsWith('image/') ? (
                  <img
                    src={att.url}
                    alt={att.original_name}
                    className="h-7 w-7 rounded border border-black/10 object-cover transition hover:scale-110"
                  />
                ) : (
                  <StatusTag tone="blue">附件</StatusTag>
                )}
              </a>
            ))}
            {r.attachments.length > 2 && (
              <span className="text-[11px] text-black/50">+{r.attachments.length - 2}</span>
            )}
          </div>
        ),
    },
    {
      key: 'actions',
      title: '操作',
      render: (r) => (
        <div className="flex items-center gap-2.5">
          <Button variant="link" size="xs" icon={<Edit3 className="h-3 w-3" />} onClick={() => openEditModal(r)}>
            编辑
          </Button>
          <Button variant="link-danger" size="xs" icon={<Trash2 className="h-3 w-3" />} onClick={() => void handleDelete(r)}>
            删除
          </Button>
        </div>
      ),
    },
  ];

  return (
    <div className="space-y-3.5">
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <div className="ant-card flex items-center justify-between px-4 py-3">
          <div>
            <div className="text-xs text-black/50">资质总数</div>
            <div className="mt-1 text-2xl font-semibold text-black/88">{stats.total}</div>
          </div>
          <FileCheck2 className="h-8 w-8 text-[var(--brand-primary)]/70" />
        </div>
        <div className="ant-card flex items-center justify-between px-4 py-3">
          <div>
            <div className="text-xs text-black/50">有效资质</div>
            <div className="mt-1 text-2xl font-semibold text-emerald-600">{stats.valid}</div>
          </div>
          <CheckCircle2 className="h-8 w-8 text-emerald-500/70" />
        </div>
        <div className="ant-card flex items-center justify-between px-4 py-3">
          <div>
            <div className="text-xs text-black/50">即将过期（30天内）</div>
            <div className="mt-1 text-2xl font-semibold text-amber-600">{stats.expiring}</div>
          </div>
          <AlertTriangle className="h-8 w-8 text-amber-500/70" />
        </div>
        <div className="ant-card flex items-center justify-between px-4 py-3">
          <div>
            <div className="text-xs text-black/50">已过期</div>
            <div className="mt-1 text-2xl font-semibold text-red-600">{stats.expired}</div>
          </div>
          <XCircle className="h-8 w-8 text-red-500/70" />
        </div>
      </div>

      <SearchCard
        onReset={() => {
          setKeyword('');
          setTenantFilter('');
          setStatusFilter('');
        }}
      >
        <div className="flex items-center gap-2">
          <span className="shrink-0 text-xs text-black/65">关键字</span>
          <input
            className="ant-input h-8 w-56 px-2.5 text-xs"
            value={keyword}
            onChange={(e) => setKeyword(e.target.value)}
            placeholder="姓名 / 账号 / 资质编码 / 证书编号"
          />
        </div>
        <div className="flex items-center gap-2">
          <span className="shrink-0 text-xs text-black/65">所属单位</span>
          <select
            className="ant-input h-8 w-40 px-2 text-xs"
            value={tenantFilter}
            onChange={(e) => setTenantFilter(e.target.value)}
          >
            <option value="">全部单位</option>
            {tenantOpts.map((t) => (
              <option key={t.id} value={t.id}>
                {t.label}
              </option>
            ))}
          </select>
        </div>
        <div className="flex items-center gap-2">
          <span className="shrink-0 text-xs text-black/65">状态</span>
          <select
            className="ant-input h-8 w-32 px-2 text-xs"
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value as '' | CertStatus)}
          >
            <option value="">全部状态</option>
            <option value="valid">有效</option>
            <option value="expiring">即将过期</option>
            <option value="expired">已过期</option>
          </select>
        </div>
      </SearchCard>

      <ProTable
        title={`人员扩展资质列表（${filteredRecords.length} / ${allRecords.length}）`}
        columns={columns}
        data={filteredRecords}
        rowKey={(r) => r.rowKey}
        loading={loading}
        onRefresh={() => void loadData()}
        toolbarRight={
          <Button variant="primary" size="sm" icon={<Plus className="h-3.5 w-3.5" />} onClick={openCreateModal}>
            新增资质
          </Button>
        }
      />

      <ModalDialog
        open={modalOpen}
        title={editing ? `编辑扩展资质 — ${editing.displayName}` : '新增用户扩展资质'}
        onClose={() => setModalOpen(false)}
        maxWidthClass="max-w-lg"
      >
          <form onSubmit={handleSave} className="space-y-3.5 text-xs">
            <div>
              <label className="tian-required mb-1 block font-medium text-black/75">所属用户</label>
              <select
                required
                className="ant-input h-9 w-full px-2.5 text-xs"
                value={formUserId}
                onChange={(e) => setFormUserId(e.target.value)}
                disabled={Boolean(editing)}
              >
                {users.map((u) => (
                  <option key={u.id} value={u.id}>
                    {u.display_name}（{u.username}）
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label className="tian-required mb-1 block font-medium text-black/75">资质编码</label>
              <input
                required
                list="qual-key-presets"
                className="ant-input h-9 w-full px-2.5 font-mono text-xs"
                value={formCertKey}
                onChange={(e) => setFormCertKey(e.target.value)}
                disabled={Boolean(editing)}
                placeholder="如 safety_officer"
              />
              <datalist id="qual-key-presets">
                {PRESET_CERT_KEYS.map((p) => (
                  <option key={p.value} value={p.value}>
                    {p.label}
                  </option>
                ))}
              </datalist>
            </div>
            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="mb-1 block font-medium text-black/75">证书编号</label>
                <input
                  className="ant-input h-9 w-full px-2.5 font-mono text-xs"
                  value={formCertNo}
                  onChange={(e) => setFormCertNo(e.target.value)}
                  placeholder="如 CERT-2026-001"
                />
              </div>
              <div>
                <label className="mb-1 block font-medium text-black/75">资质等级</label>
                <select
                  className="ant-input h-9 w-full px-2.5 text-xs"
                  value={formLevel}
                  onChange={(e) => setFormLevel(e.target.value)}
                >
                  <option value="L1">L1</option>
                  <option value="L2">L2</option>
                  <option value="L3">L3</option>
                  <option value="L4">L4</option>
                </select>
              </div>
            </div>
            <div>
              <label className="tian-required mb-1 block font-medium text-black/75">有效期至</label>
              <input
                required
                type="date"
                className="ant-input h-9 w-full px-2.5 text-xs"
                value={formValidUntil}
                onChange={(e) => setFormValidUntil(e.target.value)}
              />
            </div>
            <div>
              <label className="mb-1 block font-medium text-black/75">证书图片 / 附件</label>
              <FileUploadWidget
                bizType="QUAL_ATTACHMENT"
                bizId={`${formUserId}:${formCertKey.trim() || 'cert'}`}
                label="上传证书图片 / 附件"
                value={formAttachments}
                onChange={setFormAttachments}
              />
            </div>
            <div className="flex justify-end gap-2 border-t border-[#f0f0f0] pt-3">
              <Button variant="default" size="md" onClick={() => setModalOpen(false)}>
                取消
              </Button>
              <Button type="submit" variant="primary" size="md" loading={saving}>
                保存
              </Button>
            </div>
        </form>
      </ModalDialog>
    </div>
  );
};
