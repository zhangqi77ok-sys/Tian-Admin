import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  Activity,
  CheckCircle2,
  Plus,
  ShieldAlert,
  ShieldCheck,
  Trees,
} from 'lucide-react';
import { ModalDialog } from '../components/ModalDialog';
import { Button } from '../components/ui/Button';
import { MenuCheckboxTree } from '../components/ui/MenuCheckboxTree';
import { ProTable, type ProColumn } from '../components/ui/ProTable';
import { SearchCard } from '../components/ui/SearchCard';
import { SplitLayout } from '../components/ui/SplitLayout';
import { StatusTag, type TagTone } from '../components/ui/StatusTag';
import { TenantTree, buildIndentedTenantOptions } from '../components/ui/TenantTree';
import { useApp } from '../context/AppContext';
import { useDict } from '../context/DictContext';
import { apiClient, isAbortError } from '../lib/apiClient';
import type {
  DepartmentOut,
  DrilldownCheckResponse,
  MenuOut,
  TenantCreate,
  TenantOut,
} from '../types/api';

const ISOLATION_LABELS: Record<string, { label: string; tone: TagTone }> = {
  SHARED_ROW: { label: '共享库隔离', tone: 'default' },
  DEDICATED_SCHEMA: { label: '独立库表', tone: 'blue' },
  DEDICATED_DB: { label: '独立数据库', tone: 'purple' },
};

function getTenantTypeDisplay(
  t: TenantOut,
  tDict: (typeCode: string, value?: string | number | null, backendLabel?: string | null) => {
    label: string;
    tone: TagTone;
  }
): { label: string; tone: TagTone } {
  if (t.is_platform) {
    return { label: '平台总部', tone: 'cyan' };
  }
  switch (t.tenant_type) {
    case 'GROUP':
      return { label: '集团总部', tone: 'purple' };
    case 'SUBSIDIARY':
      return { label: '子公司', tone: 'blue' };
    case 'PLANT':
      return { label: '下属基地', tone: 'green' };
    default:
      return tDict('tenant_type', t.tenant_type, t.tenant_type_label);
  }
}

function buildReadablePathMap<T extends { id: string; parent_id: string | null; name: string }>(
  items: T[]
): Map<string, string> {
  const byId = new Map<string, T>();
  for (const item of items) byId.set(item.id, item);

  const cache = new Map<string, string>();
  const resolve = (id: string, guard = new Set<string>()): string => {
    const cached = cache.get(id);
    if (cached) return cached;
    const item = byId.get(id);
    if (!item || guard.has(id)) return '';
    guard.add(id);
    const result =
      item.parent_id && byId.has(item.parent_id)
        ? `${resolve(item.parent_id, guard)} / ${item.name}`
        : item.name;
    cache.set(id, result);
    return result;
  };

  for (const item of items) resolve(item.id);
  return cache;
}

interface TenantsOrgPageProps {
  mode?: 'tenants' | 'org-grids';
}

export const TenantsOrgPage: React.FC<TenantsOrgPageProps> = ({ mode = 'tenants' }) => {
  const { allTenants, session, refreshTenants, notifySuccess, inspectTrace, refreshMenus } =
    useApp();
  const { tDict } = useDict();

  const [selectedTenantId, setSelectedTenantId] = useState<string>('');
  const [keyword, setKeyword] = useState('');
  const [typeFilter, setTypeFilter] = useState('');
  const [isolationFilter, setIsolationFilter] = useState('');

  const [departments, setDepartments] = useState<DepartmentOut[]>([]);
  const [loadingOrg, setLoadingOrg] = useState(false);

  const [drilldownResult, setDrilldownResult] = useState<{
    data: DrilldownCheckResponse;
    traceId: string;
    targetName: string;
  } | null>(null);
  const [strictMode, setStrictMode] = useState(true);

  // Create Tenant Modal
  const [createOpen, setCreateOpen] = useState(false);
  const [creating, setCreating] = useState(false);
  const [formParentId, setFormParentId] = useState<string>('');
  const [formCode, setFormCode] = useState('');
  const [formName, setFormName] = useState('');
  const [formType, setFormType] = useState<'GROUP' | 'SUBSIDIARY' | 'PLANT'>('PLANT');
  const [formIso, setFormIso] = useState<'SHARED_ROW' | 'DEDICATED_SCHEMA' | 'DEDICATED_DB'>(
    'SHARED_ROW'
  );
  const [formShard, setFormShard] = useState('shard_01');

  // Tenant Menu Ceiling Modal
  const [menusTree, setMenusTree] = useState<MenuOut[]>([]);
  const [tenantMenuTarget, setTenantMenuTarget] = useState<TenantOut | null>(null);
  const [tenantMenuChecked, setTenantMenuChecked] = useState<string[]>([]);
  const [savingTenantMenus, setSavingTenantMenus] = useState(false);

  // Department CRUD Modal
  const [deptModalOpen, setDeptModalOpen] = useState(false);
  const [editingDept, setEditingDept] = useState<DepartmentOut | null>(null);
  const [dParentId, setDParentId] = useState('');
  const [dCode, setDCode] = useState('');
  const [dName, setDName] = useState('');
  const [savingDept, setSavingDept] = useState(false);

  useEffect(() => {
    if (!selectedTenantId) {
      if (mode === 'org-grids') {
        const plant =
          allTenants.find((t) => t.code === 'plant-1') ||
          allTenants.find((t) => t.id === session?.effective_tenant_id) ||
          allTenants[0];
        if (plant) setSelectedTenantId(plant.id);
      } else if (session?.effective_tenant_id) {
        setSelectedTenantId(session.effective_tenant_id);
      } else if (allTenants[0]) {
        setSelectedTenantId(allTenants[0].id);
      }
    }
  }, [allTenants, selectedTenantId, session?.effective_tenant_id, mode]);

  const selectedTenant = useMemo(
    () => allTenants.find((t) => t.id === selectedTenantId) || null,
    [allTenants, selectedTenantId]
  );

  const loadDepartments = useCallback(async (tenantId: string, signal?: AbortSignal) => {
    if (!tenantId) return;
    setLoadingOrg(true);
    try {
      const res = await apiClient.get<DepartmentOut[]>(
        `/iam-api/api/v1/departments?tenant_id=${encodeURIComponent(tenantId)}`,
        { silentError: true, operationName: 'GET /api/v1/departments', signal, dedupe: false }
      );
      if (!signal?.aborted) setDepartments(res.data || []);
    } catch (err) {
      if (isAbortError(err)) return;
      setDepartments([]);
    } finally {
      if (!signal?.aborted) setLoadingOrg(false);
    }
  }, []);

  useEffect(() => {
    if (!selectedTenantId || mode !== 'org-grids') return;
    const controller = new AbortController();
    void loadDepartments(selectedTenantId, controller.signal);
    return () => controller.abort();
  }, [selectedTenantId, mode, loadDepartments]);

  useEffect(() => {
    if (mode !== 'tenants') return;
    const controller = new AbortController();
    void apiClient
      .get<MenuOut[]>('/iam-api/api/v1/menus?tree=true', {
        silentError: true,
        operationName: 'GET /api/v1/menus?tree=true',
        signal: controller.signal,
      })
      .then((res) => setMenusTree(res.data || []))
      .catch(() => {});
    return () => controller.abort();
  }, [mode]);

  const tenantPathMap = useMemo(() => buildReadablePathMap(allTenants), [allTenants]);
  const deptPathMap = useMemo(() => buildReadablePathMap(departments), [departments]);
  const indentedTenantOptions = useMemo(() => buildIndentedTenantOptions(allTenants), [allTenants]);

  const filteredTableTenants = useMemo(() => {
    return allTenants.filter((t) => {
      if (selectedTenant && !t.path.startsWith(selectedTenant.path)) return false;
      if (keyword.trim()) {
        const q = keyword.trim().toLowerCase();
        if (!t.name.toLowerCase().includes(q) && !t.code.toLowerCase().includes(q)) return false;
      }
      if (typeFilter) {
        if (typeFilter === 'PLATFORM') {
          if (!t.is_platform) return false;
        } else if (t.tenant_type !== typeFilter || t.is_platform) {
          return false;
        }
      }
      if (isolationFilter && t.isolation_mode !== isolationFilter) return false;
      return true;
    });
  }, [allTenants, selectedTenant, keyword, typeFilter, isolationFilter]);

  const filteredDepts = useMemo(() => {
    const q = keyword.trim().toLowerCase();
    if (!q) return departments;
    return departments.filter(
      (d) => d.name.toLowerCase().includes(q) || d.code.toLowerCase().includes(q)
    );
  }, [departments, keyword]);

  const handleSelectTenant = useCallback((id: string) => {
    setSelectedTenantId(id);
    setDrilldownResult(null);
  }, []);

  const handleTestDrilldown = useCallback(
    async (targetTenant: TenantOut) => {
      setDrilldownResult(null);
      const params = new URLSearchParams();
      params.set('enforce', String(strictMode));
      if (session) {
        params.set('actor_root_tenant_id', session.root_tenant_id);
        params.set('actor_scope_path', session.effective_tenant_path);
      }
      try {
        const res = await apiClient.get<DrilldownCheckResponse>(
          `/iam-api/api/v1/tenants/${encodeURIComponent(targetTenant.id)}/drilldown-check?${params.toString()}`,
          { operationName: 'GET /api/v1/tenants/{id}/drilldown-check' }
        );
        setDrilldownResult({
          data: res.data,
          traceId: res.traceId,
          targetName: targetTenant.name,
        });
        if (res.data.allowed) {
          notifySuccess(`权限校验通过：允许访问「${targetTenant.name}」`, res.traceId);
        }
      } catch {
        // handled globally
      }
    },
    [strictMode, session, notifySuccess]
  );

  const openTenantMenusModal = useCallback(async (t: TenantOut) => {
    setTenantMenuTarget(t);
    setTenantMenuChecked([]);
    try {
      const res = await apiClient.get<{ menu_ids?: string[] }>(
        `/iam-api/api/v1/tenants/${encodeURIComponent(t.id)}/menus`,
        { silentError: true, operationName: 'GET /api/v1/tenants/{id}/menus', dedupe: false }
      );
      setTenantMenuChecked(Array.isArray(res.data?.menu_ids) ? res.data.menu_ids : []);
    } catch {
      // leave empty
    }
  }, []);

  const handleSaveTenantMenus = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!tenantMenuTarget) return;
    setSavingTenantMenus(true);
    try {
      const res = await apiClient.put(
        `/iam-api/api/v1/tenants/${encodeURIComponent(tenantMenuTarget.id)}/menus`,
        { menu_ids: tenantMenuChecked },
        { operationName: 'PUT /api/v1/tenants/{id}/menus' }
      );
      setTenantMenuTarget(null);
      notifySuccess(`已更新「${tenantMenuTarget.name}」的菜单权限范围`, res.traceId);
      await refreshTenants();
      await refreshMenus();
    } catch {
      // handled globally
    } finally {
      setSavingTenantMenus(false);
    }
  };

  const openCreateRootGroupModal = useCallback(() => {
    setFormParentId('');
    setFormType('GROUP');
    setFormIso('SHARED_ROW');
    setFormShard('shard_01');
    setFormCode(`group-${Math.floor(10 + Math.random() * 89)}`);
    setFormName('');
    setCreateOpen(true);
  }, []);

  const openCreateChildModal = useCallback((parent: TenantOut | null) => {
    setFormParentId(parent?.id || '');
    setFormType(
      parent?.tenant_type === 'GROUP'
        ? 'SUBSIDIARY'
        : parent?.tenant_type === 'SUBSIDIARY'
          ? 'PLANT'
          : 'PLANT'
    );
    setFormShard(parent?.db_shard_key || 'shard_01');
    setFormCode(`unit-${Math.floor(10 + Math.random() * 89)}`);
    setFormName('');
    setCreateOpen(true);
  }, []);

  const handleCreateTenant = async (e: React.FormEvent) => {
    e.preventDefault();
    setCreating(true);
    try {
      const payload: TenantCreate = {
        code: formCode.trim(),
        name: formName.trim(),
        tenant_type: formType,
        parent_id: formParentId || null,
        isolation_mode: formIso,
        db_shard_key: formShard.trim() || null,
        feature_flags: [],
        allow_group_drilldown: true,
      };
      const res = await apiClient.post<TenantOut>('/iam-api/api/v1/tenants', payload, {
        operationName: 'POST /api/v1/tenants',
      });
      setCreateOpen(false);
      await refreshTenants();
      setSelectedTenantId(res.data.id);
      notifySuccess(`已新增单位「${res.data.name}」`, res.traceId);
    } catch {
      // handled globally
    } finally {
      setCreating(false);
    }
  };

  const openDeptModal = useCallback((dept?: DepartmentOut, defaultParentId = '') => {
    setEditingDept(dept || null);
    setDParentId(dept?.parent_id || defaultParentId);
    setDCode(dept?.code || `dept-${Math.floor(10 + Math.random() * 89)}`);
    setDName(dept?.name || '');
    setDeptModalOpen(true);
  }, []);

  const handleSaveDept = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedTenantId) return;
    setSavingDept(true);
    try {
      if (editingDept) {
        const res = await apiClient.put<DepartmentOut>(
          `/iam-api/api/v1/departments/${encodeURIComponent(editingDept.id)}`,
          { name: dName.trim(), code: dCode.trim(), parent_id: dParentId || null },
          { operationName: 'PUT /api/v1/departments/{id}' }
        );
        notifySuccess(`已更新部门「${res.data.name}」`, res.traceId);
      } else {
        const res = await apiClient.post<DepartmentOut>(
          '/iam-api/api/v1/departments',
          {
            tenant_id: selectedTenantId,
            code: dCode.trim(),
            name: dName.trim(),
            parent_id: dParentId || null,
          },
          { operationName: 'POST /api/v1/departments' }
        );
        notifySuccess(`已新增部门「${res.data.name}」`, res.traceId);
      }
      setDeptModalOpen(false);
      await loadDepartments(selectedTenantId);
    } catch {
      // handled globally
    } finally {
      setSavingDept(false);
    }
  };

  const handleDeleteDept = useCallback(
    async (dept: DepartmentOut) => {
      if (!window.confirm(`确定删除部门「${dept.name}」吗？`)) return;
      try {
        const res = await apiClient.delete(
          `/iam-api/api/v1/departments/${encodeURIComponent(dept.id)}`,
          { operationName: 'DELETE /api/v1/departments/{id}' }
        );
        notifySuccess(`已删除部门「${dept.name}」`, res.traceId);
        await loadDepartments(selectedTenantId);
      } catch {
        // handled globally
      }
    },
    [notifySuccess, loadDepartments, selectedTenantId]
  );

  const tenantColumns: ProColumn<TenantOut>[] = useMemo(
    () => [
      {
        key: 'name',
        title: '单位名称 / 编码',
        width: '185px',
        render: (t) => (
          <div>
            <div className="font-medium text-black/88">{t.name}</div>
            <div className="font-mono text-[11.5px] text-black/45">{t.code}</div>
          </div>
        ),
        csvValue: (t) => `${t.name} (${t.code})`,
      },
      {
        key: 'type',
        title: '单位类型',
        width: '115px',
        render: (t) => {
          const item = getTenantTypeDisplay(t, tDict);
          return <StatusTag tone={item.tone}>{item.label}</StatusTag>;
        },
        csvValue: (t) => getTenantTypeDisplay(t, tDict).label,
      },
      {
        key: 'isolation',
        title: '隔离方式',
        width: '115px',
        render: (t) => {
          const iso =
            ISOLATION_LABELS[t.isolation_mode] ||
            tDict('isolation_mode', t.isolation_mode, t.isolation_mode_label);
          return (
            <span title={`数据分区：${t.db_shard_key}`}>
              <StatusTag tone={iso.tone}>{iso.label}</StatusTag>
            </span>
          );
        },
        csvValue: (t) =>
          ISOLATION_LABELS[t.isolation_mode]?.label || t.isolation_mode_label || t.isolation_mode,
      },
      {
        key: 'menus',
        title: '菜单权限',
        width: '145px',
        render: (t) => {
          const count = t.menu_count;
          return (
            <button
              type="button"
              onClick={() => void openTenantMenusModal(t)}
              className="hover:opacity-80"
            >
              <StatusTag tone={count && count > 0 ? 'purple' : 'default'}>
                {count && count > 0 ? `已授权 ${count} 项` : '配置菜单'}
              </StatusTag>
            </button>
          );
        },
        csvValue: (t) => String(t.menu_count ?? 0),
      },
      {
        key: 'path',
        title: '所属层级',
        render: (t) => (
          <span
            className="block max-w-[260px] text-[12.5px] leading-snug text-black/65"
            title={`系统路径：${t.path}`}
          >
            {tenantPathMap.get(t.id) || t.name}
          </span>
        ),
        csvValue: (t) => tenantPathMap.get(t.id) || t.name,
      },
      {
        key: 'actions',
        title: '操作',
        width: '215px',
        align: 'right',
        render: (t) => (
          <div className="inline-flex items-center gap-2 text-[12.5px] whitespace-nowrap">
            <button
              type="button"
              onClick={() => void openTenantMenusModal(t)}
              className="text-[#722ed1] hover:underline"
            >
              菜单权限
            </button>
            <span className="text-black/15">|</span>
            <button
              type="button"
              onClick={() => openCreateChildModal(t)}
              className="brand-text hover:underline"
            >
              新增下级
            </button>
            <span className="text-black/15">|</span>
            <button
              type="button"
              disabled={!session}
              onClick={() => void handleTestDrilldown(t)}
              className="text-[#d46b08] hover:underline disabled:opacity-40"
            >
              访问测试
            </button>
          </div>
        ),
      },
    ],
    [openCreateChildModal, openTenantMenusModal, handleTestDrilldown, session, tDict, tenantPathMap]
  );

  const deptColumns: ProColumn<DepartmentOut>[] = useMemo(
    () => [
      {
        key: 'name',
        title: '部门名称',
        render: (d) => (
          <div className="flex items-center gap-2">
            <Trees className="h-3.5 w-3.5 text-[#1677ff]" />
            <span className="font-medium text-black/88">{d.name}</span>
          </div>
        ),
        csvValue: (d) => d.name,
      },
      {
        key: 'code',
        title: '部门编码',
        width: '140px',
        render: (d) => <StatusTag mono>{d.code}</StatusTag>,
        csvValue: (d) => d.code,
      },
      {
        key: 'path',
        title: '所属层级',
        render: (d) => (
          <span className="text-[12.5px] text-black/65" title={`系统路径：${d.dept_path}`}>
            {deptPathMap.get(d.id) || d.name}
          </span>
        ),
        csvValue: (d) => deptPathMap.get(d.id) || d.name,
      },
      {
        key: 'status',
        title: '状态',
        width: '85px',
        render: (d) => {
          const st = tDict('status', d.status);
          return (
            <StatusTag tone={st.tone} dot>
              {st.label}
            </StatusTag>
          );
        },
        csvValue: (d) => tDict('status', d.status).label,
      },
      {
        key: 'actions',
        title: '操作',
        width: '185px',
        align: 'right',
        render: (d) => (
          <div className="inline-flex items-center gap-2 text-[12.5px] whitespace-nowrap">
            <button
              type="button"
              onClick={() => openDeptModal(undefined, d.id)}
              className="brand-text hover:underline"
            >
              新增下级
            </button>
            <span className="text-black/15">|</span>
            <button
              type="button"
              onClick={() => openDeptModal(d)}
              className="brand-text hover:underline"
            >
              编辑
            </button>
            <span className="text-black/15">|</span>
            <button
              type="button"
              onClick={() => void handleDeleteDept(d)}
              className="text-[#cf1322] hover:underline"
            >
              删除
            </button>
          </div>
        ),
      },
    ],
    [tDict, deptPathMap, openDeptModal, handleDeleteDept]
  );

  const leftTreeCard = (
    <TenantTree
      tenants={allTenants}
      selectedId={selectedTenantId}
      onSelect={handleSelectTenant}
      title={mode === 'tenants' ? '组织架构树' : '选择所属单位'}
      showAllOption={mode === 'tenants'}
      allLabel="全部单位"
      allCount={allTenants.length}
      sessionRootTenantId={session?.root_tenant_id ?? null}
    />
  );

  return (
    <>
      <SplitLayout
        left={leftTreeCard}
        right={
          mode === 'tenants' ? (
            <>
              <SearchCard
                onSearch={() => void refreshTenants()}
                onReset={() => {
                  setKeyword('');
                  setTypeFilter('');
                  setIsolationFilter('');
                  setSelectedTenantId('');
                }}
              >
                <div className="flex items-center gap-2">
                  <label className="text-[13px] text-black/75" htmlFor="t-kw">
                    单位名称:
                  </label>
                  <input
                    id="t-kw"
                    value={keyword}
                    onChange={(e) => setKeyword(e.target.value)}
                    placeholder="名称或编码"
                    className="ant-input h-8 w-40 px-2.5 text-[13px]"
                  />
                </div>
                <div className="flex items-center gap-2">
                  <label className="text-[13px] text-black/75" htmlFor="t-tp">
                    单位类型:
                  </label>
                  <select
                    id="t-tp"
                    value={typeFilter}
                    onChange={(e) => setTypeFilter(e.target.value)}
                    className="ant-input h-8 w-36 px-2 text-[13px]"
                  >
                    <option value="">全部</option>
                    <option value="PLATFORM">平台总部</option>
                    <option value="GROUP">集团总部</option>
                    <option value="SUBSIDIARY">子公司</option>
                    <option value="PLANT">下属基地</option>
                  </select>
                </div>
                <div className="flex items-center gap-2">
                  <label className="text-[13px] text-black/75" htmlFor="t-iso-f">
                    隔离方式:
                  </label>
                  <select
                    id="t-iso-f"
                    value={isolationFilter}
                    onChange={(e) => setIsolationFilter(e.target.value)}
                    className="ant-input h-8 w-36 px-2 text-[13px]"
                  >
                    <option value="">全部</option>
                    <option value="SHARED_ROW">共享库隔离</option>
                    <option value="DEDICATED_SCHEMA">独立库表</option>
                    <option value="DEDICATED_DB">独立数据库</option>
                  </select>
                </div>
              </SearchCard>

              {drilldownResult && (
                <div
                  className={`flex flex-wrap items-center justify-between gap-2 rounded-[6px] border px-4 py-2.5 text-[13px] ${
                    drilldownResult.data.allowed
                      ? 'border-[#b7eb8f] bg-[#f6ffed] text-[#135200]'
                      : 'border-[#ffccc7] bg-[#fff2f0] text-[#820014]'
                  }`}
                >
                  <div className="flex items-center gap-2">
                    {drilldownResult.data.allowed ? (
                      <CheckCircle2 className="h-4 w-4 text-[#52c41a]" />
                    ) : (
                      <ShieldAlert className="h-4 w-4 text-[#ff4d4f]" />
                    )}
                    <span>
                      <strong>
                        {drilldownResult.data.allowed
                          ? `允许访问「${drilldownResult.targetName}」`
                          : `无权访问「${drilldownResult.targetName}」`}
                      </strong>{' '}
                      — {drilldownResult.data.reason}
                    </span>
                  </div>
                  <button
                    type="button"
                    onClick={() => inspectTrace(drilldownResult.traceId)}
                    className="inline-flex items-center gap-1 rounded-[4px] border border-current/25 bg-white px-2.5 py-1 text-[12px] font-medium"
                  >
                    <Activity className="h-3 w-3" />
                    查看日志
                  </button>
                </div>
              )}

              <ProTable
                title={selectedTenant ? `${selectedTenant.name} 及下属单位` : '全部单位台账'}
                columns={tenantColumns}
                data={filteredTableTenants}
                rowKey={(t) => t.id}
                selectable
                onRefresh={() => void refreshTenants()}
                exportFilename="platform-tenants"
                toolbarLeft={
                  <div className="flex flex-wrap items-center gap-2">
                    <Button
                      variant="primary"
                      size="md"
                      icon={<Plus className="h-3.5 w-3.5" />}
                      onClick={openCreateRootGroupModal}
                    >
                      新增顶级集团
                    </Button>
                    <Button
                      variant="default"
                      size="md"
                      icon={<Plus className="h-3.5 w-3.5" />}
                      onClick={() => openCreateChildModal(selectedTenant)}
                    >
                      新增下级单位
                    </Button>
                    {selectedTenant && (
                      <Button
                        variant="default"
                        size="md"
                        disabled={!session}
                        icon={<ShieldCheck className="h-3.5 w-3.5 text-[#1677ff]" />}
                        onClick={() => void handleTestDrilldown(selectedTenant)}
                      >
                        权限校验
                      </Button>
                    )}
                    <label
                      title="无权限时直接拦截提示"
                      className="inline-flex cursor-pointer items-center gap-1.5 text-[12px] text-black/60"
                    >
                      <input
                        type="checkbox"
                        checked={strictMode}
                        onChange={(e) => setStrictMode(e.target.checked)}
                        className="h-3.5 w-3.5 rounded"
                      />
                      严格模式
                    </label>
                  </div>
                }
                ariaLabel="租户管理列表"
              />
            </>
          ) : (
            <>
              <SearchCard
                onSearch={() => selectedTenantId && void loadDepartments(selectedTenantId)}
                onReset={() => setKeyword('')}
              >
                <div className="flex items-center gap-2">
                  <label className="text-[13px] text-black/75" htmlFor="org-kw">
                    部门名称/编码:
                  </label>
                  <input
                    id="org-kw"
                    value={keyword}
                    onChange={(e) => setKeyword(e.target.value)}
                    placeholder="搜索部门名称或编码"
                    className="ant-input h-8 w-52 px-2.5 text-[13px]"
                  />
                </div>
              </SearchCard>

              <ProTable
                title={`${selectedTenant?.name || '当前单位'} — 部门管理`}
                columns={deptColumns}
                data={filteredDepts}
                rowKey={(d) => d.id}
                loading={loadingOrg}
                onRefresh={() => selectedTenantId && void loadDepartments(selectedTenantId)}
                exportFilename="platform-departments"
                toolbarLeft={
                  <Button
                    variant="primary"
                    size="md"
                    disabled={!selectedTenantId}
                    icon={<Plus className="h-3.5 w-3.5" />}
                    onClick={() => openDeptModal()}
                  >
                    新增部门
                  </Button>
                }
                emptyText="当前选中单位暂无部门数据，点击「新增部门」即可创建"
                ariaLabel="部门管理表"
              />
            </>
          )
        }
      />

      {/* Create Root Group / Child Unit Modal */}
      <ModalDialog
        open={createOpen}
        onClose={() => setCreateOpen(false)}
        title={formType === 'GROUP' && !formParentId ? '新增顶级集团' : '新增下级单位'}
        subtitle="创建后可在表格中点击「菜单权限」配置该单位可用的菜单与按钮范围"
      >
        <form onSubmit={handleCreateTenant} className="space-y-4 text-[13px]">
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="tian-required mb-1 block font-medium text-black/80" htmlFor="t-name">
                单位名称
              </label>
              <input
                id="t-name"
                required
                autoFocus
                value={formName}
                onChange={(e) => setFormName(e.target.value)}
                placeholder="例如 华东三号基地"
                className="ant-input h-8.5 w-full px-3 text-[13px]"
              />
            </div>
            <div>
              <label className="tian-required mb-1 block font-medium text-black/80" htmlFor="t-code">
                单位编码
              </label>
              <input
                id="t-code"
                required
                value={formCode}
                onChange={(e) => setFormCode(e.target.value)}
                className="ant-input h-8.5 w-full px-3 font-mono text-[12.5px]"
              />
            </div>
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="mb-1 block font-medium text-black/80" htmlFor="t-parent">
                所属上级单位
              </label>
              <select
                id="t-parent"
                value={formParentId}
                onChange={(e) => setFormParentId(e.target.value)}
                className="ant-input h-8.5 w-full px-2.5 text-[12.5px]"
              >
                <option value="">（无，作为顶级集团）</option>
                {indentedTenantOptions.map((opt) => (
                  <option key={opt.id} value={opt.id}>
                    {opt.label}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label className="tian-required mb-1 block font-medium text-black/80" htmlFor="t-type">
                单位类型
              </label>
              <select
                id="t-type"
                value={formType}
                onChange={(e) => setFormType(e.target.value as 'GROUP' | 'SUBSIDIARY' | 'PLANT')}
                className="ant-input h-8.5 w-full px-2.5 text-[12.5px]"
              >
                <option value="GROUP">集团总部</option>
                <option value="SUBSIDIARY">子公司</option>
                <option value="PLANT">下属基地</option>
              </select>
            </div>
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="tian-required mb-1 block font-medium text-black/80" htmlFor="t-iso">
                隔离方式
              </label>
              <select
                id="t-iso"
                value={formIso}
                onChange={(e) =>
                  setFormIso(
                    e.target.value as 'SHARED_ROW' | 'DEDICATED_SCHEMA' | 'DEDICATED_DB'
                  )
                }
                className="ant-input h-8.5 w-full px-2.5 text-[12.5px]"
              >
                <option value="SHARED_ROW">共享库隔离</option>
                <option value="DEDICATED_SCHEMA">独立库表</option>
                <option value="DEDICATED_DB">独立数据库</option>
              </select>
            </div>
            <div>
              <label className="mb-1 block font-medium text-black/80" htmlFor="t-shard">
                数据分区标识
              </label>
              <input
                id="t-shard"
                value={formShard}
                onChange={(e) => setFormShard(e.target.value)}
                placeholder="默认自动继承上级"
                className="ant-input h-8.5 w-full px-3 text-[12.5px]"
              />
            </div>
          </div>

          <div className="flex justify-end gap-2 pt-2">
            <Button variant="default" size="md" onClick={() => setCreateOpen(false)}>
              取消
            </Button>
            <Button type="submit" variant="primary" size="md" loading={creating}>
              {creating ? '创建中…' : '确认创建'}
            </Button>
          </div>
        </form>
      </ModalDialog>

      {/* Tenant Menu Ceiling Modal */}
      <ModalDialog
        open={tenantMenuTarget !== null}
        onClose={() => setTenantMenuTarget(null)}
        title={`配置租户菜单权限 — ${tenantMenuTarget?.name || ''}`}
        subtitle="勾选此租户允许使用的菜单与按钮范围；该租户管理员只能在勾选范围内为下属角色分配权限。"
        maxWidthClass="w-[min(94vw,44rem)]"
      >
        <form onSubmit={handleSaveTenantMenus} className="space-y-4 text-[13px]">
          <MenuCheckboxTree
            nodes={menusTree}
            checkedIds={tenantMenuChecked}
            onChange={setTenantMenuChecked}
            maxHeightClass="max-h-80"
          />
          <div className="flex items-center justify-between pt-1">
            <span className="text-[12px] text-black/55">
              已勾选 <strong>{tenantMenuChecked.length}</strong> 项菜单/按钮
            </span>
            <div className="flex gap-2">
              <Button variant="default" size="md" onClick={() => setTenantMenuTarget(null)}>
                取消
              </Button>
              <Button type="submit" variant="primary" size="md" loading={savingTenantMenus}>
                {savingTenantMenus ? '保存中…' : '保存授权'}
              </Button>
            </div>
          </div>
        </form>
      </ModalDialog>

      {/* Department Create/Edit Modal */}
      <ModalDialog
        open={deptModalOpen}
        onClose={() => setDeptModalOpen(false)}
        title={editingDept ? `编辑部门 — ${editingDept.name}` : '新增部门'}
        subtitle={selectedTenant ? `所属单位：${selectedTenant.name}` : undefined}
      >
        <form onSubmit={handleSaveDept} className="space-y-3.5 text-[13px]">
          <div>
            <label className="mb-1 block font-medium text-black/80" htmlFor="dp-parent">
              上级部门（可选）
            </label>
            <select
              id="dp-parent"
              value={dParentId}
              onChange={(e) => setDParentId(e.target.value)}
              className="ant-input h-8.5 w-full px-2.5"
            >
              <option value="">（顶级部门）</option>
              {departments
                .filter((d) => d.id !== editingDept?.id)
                .map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.name}
                  </option>
                ))}
            </select>
          </div>
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="tian-required mb-1 block font-medium text-black/80" htmlFor="dp-name">
                部门名称
              </label>
              <input
                id="dp-name"
                required
                autoFocus
                value={dName}
                onChange={(e) => setDName(e.target.value)}
                placeholder="例如 综合管理部"
                className="ant-input h-8.5 w-full px-3"
              />
            </div>
            <div>
              <label className="tian-required mb-1 block font-medium text-black/80" htmlFor="dp-code">
                部门编码
              </label>
              <input
                id="dp-code"
                required
                value={dCode}
                onChange={(e) => setDCode(e.target.value)}
                className="ant-input h-8.5 w-full px-3 font-mono text-[12.5px]"
              />
            </div>
          </div>
          <div className="flex justify-end gap-2 pt-2">
            <Button variant="default" size="md" onClick={() => setDeptModalOpen(false)}>
              取消
            </Button>
            <Button type="submit" variant="primary" size="md" loading={savingDept}>
              {savingDept ? '保存中…' : '保 存'}
            </Button>
          </div>
        </form>
      </ModalDialog>
    </>
  );
};
