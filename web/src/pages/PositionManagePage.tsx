import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { Plus } from 'lucide-react';
import { ModalDialog } from '../components/ModalDialog';
import { Button } from '../components/ui/Button';
import { DataDenyModal } from '../components/ui/DataDenyModal';
import { ProTable, type ProColumn } from '../components/ui/ProTable';
import { SearchCard } from '../components/ui/SearchCard';
import { StatusTag } from '../components/ui/StatusTag';
import { useApp } from '../context/AppContext';
import { useDict } from '../context/DictContext';
import { apiClient } from '../lib/apiClient';
import type { PositionOut } from '../types/api';

export const PositionManagePage: React.FC = () => {
  const { session, allTenants, notifySuccess } = useApp();
  const { tDict } = useDict();

  const [positions, setPositions] = useState<PositionOut[]>([]);
  const [loading, setLoading] = useState(false);
  const [keyword, setKeyword] = useState('');
  const [statusFilter, setStatusFilter] = useState('');

  // Modal state
  const [modalOpen, setModalOpen] = useState(false);
  const [editing, setEditing] = useState<PositionOut | null>(null);
  const [pTenantId, setPTenantId] = useState('');
  const [pCode, setPCode] = useState('');
  const [pName, setPName] = useState('');
  const [pSort, setPSort] = useState('10');
  const [pStatus, setPStatus] = useState('ACTIVE');
  const [pRemark, setPRemark] = useState('');
  const [saving, setSaving] = useState(false);
  const [denyTarget, setDenyTarget] = useState<PositionOut | null>(null);

  const loadPositions = useCallback(async () => {
    setLoading(true);
    try {
      const res = await apiClient.get<PositionOut[]>('/iam-api/api/v1/positions', {
        operationName: 'GET /api/v1/positions',
        dedupe: false,
      });
      setPositions(res.data || []);
    } catch {
      // handled globally
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadPositions();
  }, [loadPositions]);

  const tenantMap = useMemo(() => {
    const m = new Map<string, string>();
    for (const t of allTenants) m.set(t.id, t.name);
    return m;
  }, [allTenants]);

  const filtered = useMemo(() => {
    return positions.filter((p) => {
      if (statusFilter && p.status !== statusFilter) return false;
      if (keyword.trim()) {
        const q = keyword.trim().toLowerCase();
        if (!p.name.toLowerCase().includes(q) && !p.code.toLowerCase().includes(q)) return false;
      }
      return true;
    });
  }, [positions, statusFilter, keyword]);

  const openModal = useCallback(
    (pos?: PositionOut) => {
      setEditing(pos || null);
      setPTenantId(pos?.tenant_id || session?.effective_tenant_id || allTenants[0]?.id || '');
      setPCode(pos?.code || '');
      setPName(pos?.name || '');
      setPSort(String(pos?.sort_order ?? 10));
      setPStatus(pos?.status || 'ACTIVE');
      setPRemark(pos?.remark || '');
      setModalOpen(true);
    },
    [session?.effective_tenant_id, allTenants]
  );

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    try {
      if (editing) {
        const res = await apiClient.put<PositionOut>(
          `/iam-api/api/v1/positions/${encodeURIComponent(editing.id)}`,
          {
            name: pName.trim(),
            sort_order: Number(pSort) || 0,
            status: pStatus,
            remark: pRemark.trim(),
          },
          { operationName: 'PUT /api/v1/positions/{id}' }
        );
        notifySuccess(`已更新岗位「${res.data.name}」`, res.traceId);
      } else {
        const res = await apiClient.post<PositionOut>(
          '/iam-api/api/v1/positions',
          {
            tenant_id: pTenantId,
            code: pCode.trim(),
            name: pName.trim(),
            sort_order: Number(pSort) || 0,
            status: pStatus,
            remark: pRemark.trim(),
          },
          { operationName: 'POST /api/v1/positions' }
        );
        notifySuccess(`已新增岗位「${res.data.name}」`, res.traceId);
      }
      setModalOpen(false);
      await loadPositions();
    } catch {
      // handled globally
    } finally {
      setSaving(false);
    }
  };

  const handleDelete = useCallback(
    async (pos: PositionOut) => {
      if (!window.confirm(`确定删除岗位「${pos.name}」吗？`)) return;
      try {
        const res = await apiClient.delete(
          `/iam-api/api/v1/positions/${encodeURIComponent(pos.id)}`,
          { operationName: 'DELETE /api/v1/positions/{id}' }
        );
        notifySuccess(`已删除岗位「${pos.name}」`, res.traceId);
        await loadPositions();
      } catch {
        // handled globally
      }
    },
    [notifySuccess, loadPositions]
  );

  const columns: ProColumn<PositionOut>[] = useMemo(
    () => [
      {
        key: 'code',
        title: '岗位编码',
        width: '150px',
        render: (p) => <StatusTag mono>{p.code}</StatusTag>,
        csvValue: (p) => p.code,
      },
      {
        key: 'name',
        title: '岗位名称',
        render: (p) => <span className="font-medium text-black/88">{p.name}</span>,
        csvValue: (p) => p.name,
      },
      {
        key: 'tenant',
        title: '所属单位',
        width: '150px',
        render: (p) => (
          <span className="text-[12.5px] text-black/70">
            {tenantMap.get(p.tenant_id) || p.tenant_id.slice(0, 8)}
          </span>
        ),
        csvValue: (p) => tenantMap.get(p.tenant_id) || p.tenant_id,
      },
      {
        key: 'sort',
        title: '显示排序',
        width: '90px',
        align: 'center',
        render: (p) => <span className="font-mono text-[12px]">{p.sort_order}</span>,
        csvValue: (p) => String(p.sort_order),
      },
      {
        key: 'status',
        title: '状态',
        width: '95px',
        render: (p) => {
          const st = tDict('status', p.status, p.status_label);
          return (
            <StatusTag tone={st.tone} dot>
              {st.label}
            </StatusTag>
          );
        },
        csvValue: (p) => p.status,
      },
      {
        key: 'remark',
        title: '备注',
        render: (p) => <span className="text-[12.5px] text-black/55">{p.remark || '-'}</span>,
        csvValue: (p) => p.remark || '',
      },
      {
        key: 'actions',
        title: '操作',
        width: '130px',
        align: 'right',
        render: (p) => (
          <div className="inline-flex items-center gap-2 text-[12.5px]">
            <Button variant="link" size="xs" onClick={() => openModal(p)}>
              编辑
            </Button>
            <span className="text-black/15">|</span>
            <Button variant="link-warning" size="xs" onClick={() => setDenyTarget(p)}>
              数据限制
            </Button>
            <span className="text-black/15">|</span>
            <Button variant="link-danger" size="xs" onClick={() => void handleDelete(p)}>
              删除
            </Button>
          </div>
        ),
      },
    ],
    [tenantMap, tDict, openModal, handleDelete]
  );

  return (
    <div className="space-y-3.5">
      <SearchCard
        onSearch={() => void loadPositions()}
        onReset={() => {
          setKeyword('');
          setStatusFilter('');
        }}
      >
        <div className="flex items-center gap-2">
          <label className="text-[13px] text-black/75" htmlFor="pos-kw">
            岗位编码 / 名称:
          </label>
          <input
            id="pos-kw"
            value={keyword}
            onChange={(e) => setKeyword(e.target.value)}
            placeholder="输入岗位编码或名称"
            className="ant-input h-8 w-48 px-2.5 text-[13px]"
          />
        </div>
        <div className="flex items-center gap-2">
          <label className="text-[13px] text-black/75" htmlFor="pos-st">
            状态:
          </label>
          <select
            id="pos-st"
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
            className="ant-input h-8 w-28 px-2 text-[13px]"
          >
            <option value="">全部</option>
            <option value="ACTIVE">正常</option>
            <option value="DISABLED">停用</option>
          </select>
        </div>
      </SearchCard>

      <ProTable
        title="岗位信息管理"
        columns={columns}
        data={filtered}
        rowKey={(p) => p.id}
        selectable
        loading={loading}
        onRefresh={() => void loadPositions()}
        exportFilename="ehs-positions"
        toolbarLeft={
          <Button
            variant="primary"
            size="md"
            icon={<Plus className="h-3.5 w-3.5" />}
            onClick={() => openModal()}
          >
            新增岗位
          </Button>
        }
        ariaLabel="岗位管理列表"
      />

      <ModalDialog
        open={modalOpen}
        onClose={() => setModalOpen(false)}
        title={editing ? '编辑岗位信息' : '新增岗位'}
      >
        <form onSubmit={handleSave} className="space-y-3.5 text-[13px]">
          {!editing && (
            <div>
              <label className="tian-required mb-1 block font-medium text-black/80" htmlFor="p-ten">
                所属单位
              </label>
              <select
                id="p-ten"
                required
                value={pTenantId}
                onChange={(e) => setPTenantId(e.target.value)}
                className="ant-input h-8.5 w-full px-2.5 text-[13px]"
              >
                {allTenants.map((t) => (
                  <option key={t.id} value={t.id}>
                    {t.name} ({t.code})
                  </option>
                ))}
              </select>
            </div>
          )}

          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="tian-required mb-1 block font-medium text-black/80" htmlFor="p-code">
                岗位编码
              </label>
              <input
                id="p-code"
                required
                disabled={Boolean(editing)}
                value={pCode}
                onChange={(e) => setPCode(e.target.value)}
                placeholder="例如 safety_director"
                className="ant-input h-8.5 w-full px-3 font-mono text-[12.5px] disabled:bg-[#f5f5f5]"
              />
            </div>
            <div>
              <label className="tian-required mb-1 block font-medium text-black/80" htmlFor="p-name">
                岗位名称
              </label>
              <input
                id="p-name"
                required
                autoFocus
                value={pName}
                onChange={(e) => setPName(e.target.value)}
                placeholder="例如 专职安全员"
                className="ant-input h-8.5 w-full px-3 text-[13px]"
              />
            </div>
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="mb-1 block font-medium text-black/80" htmlFor="p-sort">
                排序号
              </label>
              <input
                id="p-sort"
                type="number"
                value={pSort}
                onChange={(e) => setPSort(e.target.value)}
                className="ant-input h-8.5 w-full px-3 font-mono text-[12.5px]"
              />
            </div>
            <div>
              <label className="mb-1 block font-medium text-black/80" htmlFor="p-st">
                状态
              </label>
              <select
                id="p-st"
                value={pStatus}
                onChange={(e) => setPStatus(e.target.value)}
                className="ant-input h-8.5 w-full px-2.5 text-[13px]"
              >
                <option value="ACTIVE">正常</option>
                <option value="DISABLED">停用</option>
              </select>
            </div>
          </div>

          <div>
            <label className="mb-1 block font-medium text-black/80" htmlFor="p-rem">
              备注
            </label>
            <input
              id="p-rem"
              value={pRemark}
              onChange={(e) => setPRemark(e.target.value)}
              className="ant-input h-8.5 w-full px-3 text-[13px]"
            />
          </div>

          <div className="flex justify-end gap-2 pt-2">
            <Button variant="default" size="md" onClick={() => setModalOpen(false)}>
              取消
            </Button>
            <Button type="submit" variant="primary" size="md" loading={saving}>
              {saving ? '保存中…' : '保 存'}
            </Button>
          </div>
        </form>
      </ModalDialog>

      {denyTarget && (
        <DataDenyModal
          open={Boolean(denyTarget)}
          onClose={() => setDenyTarget(null)}
          subjectType="POSITION"
          subjectId={denyTarget.id}
          subjectName={denyTarget.name}
          tenantId={denyTarget.tenant_id}
        />
      )}
    </div>
  );
};
