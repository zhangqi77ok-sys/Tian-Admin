import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { BookOpen, FolderTree, Plus, Search } from 'lucide-react';
import { ModalDialog } from '../components/ModalDialog';
import { Button } from '../components/ui/Button';
import { ProTable, type ProColumn } from '../components/ui/ProTable';
import { SearchCard } from '../components/ui/SearchCard';
import { SplitLayout } from '../components/ui/SplitLayout';
import { StatusTag, type TagTone } from '../components/ui/StatusTag';
import { useApp } from '../context/AppContext';
import { useDict } from '../context/DictContext';
import { apiClient } from '../lib/apiClient';
import type { DictItemOut, DictTypeOut } from '../types/api';

interface FlatTreeItem extends DictItemOut {
  _depth: number;
}

function flattenDictTree(nodes: DictItemOut[], depth = 0): FlatTreeItem[] {
  const result: FlatTreeItem[] = [];
  const sorted = [...nodes].sort((a, b) => (a.sort_order ?? 0) - (b.sort_order ?? 0));
  for (const n of sorted) {
    result.push({ ...n, _depth: depth });
    if (n.children && n.children.length > 0) {
      result.push(...flattenDictTree(n.children, depth + 1));
    }
  }
  return result;
}

const COLOR_OPTIONS: { value: string; label: string; tone: TagTone }[] = [
  { value: 'default', label: '默认灰', tone: 'default' },
  { value: 'blue', label: '蓝色 (Blue)', tone: 'blue' },
  { value: 'green', label: '绿色 (Green)', tone: 'green' },
  { value: 'gold', label: '金色 (Gold)', tone: 'gold' },
  { value: 'orange', label: '橙色 (Orange)', tone: 'orange' },
  { value: 'red', label: '红色 (Red)', tone: 'red' },
  { value: 'purple', label: '紫色 (Purple)', tone: 'purple' },
  { value: 'cyan', label: '青色 (Cyan)', tone: 'cyan' },
];

export const DictManagePage: React.FC = () => {
  const { notifySuccess } = useApp();
  const { refreshDicts } = useDict();

  const [dictTypes, setDictTypes] = useState<DictTypeOut[]>([]);
  const [selectedCode, setSelectedCode] = useState<string>('');
  const [typeSearch, setTypeSearch] = useState('');
  const [items, setItems] = useState<DictItemOut[]>([]);
  const [itemKeyword, setItemKeyword] = useState('');
  const [loadingTypes, setLoadingTypes] = useState(false);
  const [loadingItems, setLoadingItems] = useState(false);

  // Dict Type Modal
  const [typeModalOpen, setTypeModalOpen] = useState(false);
  const [editingType, setEditingType] = useState<DictTypeOut | null>(null);
  const [tCode, setTCode] = useState('');
  const [tName, setTName] = useState('');
  const [tIsTree, setTIsTree] = useState(false);
  const [tRemark, setTRemark] = useState('');
  const [savingType, setSavingType] = useState(false);

  // Dict Item Modal
  const [itemModalOpen, setItemModalOpen] = useState(false);
  const [editingItem, setEditingItem] = useState<DictItemOut | null>(null);
  const [iParentId, setIParentId] = useState('');
  const [iLabel, setILabel] = useState('');
  const [iValue, setIValue] = useState('');
  const [iSort, setISort] = useState('10');
  const [iColor, setIColor] = useState('blue');
  const [iStatus, setIStatus] = useState('ACTIVE');
  const [iRemark, setIRemark] = useState('');
  const [savingItem, setSavingItem] = useState(false);

  const loadTypes = useCallback(async () => {
    setLoadingTypes(true);
    try {
      const res = await apiClient.get<DictTypeOut[]>('/iam-api/api/v1/dicts/types', {
        operationName: 'GET /api/v1/dicts/types',
        dedupe: false,
      });
      setDictTypes(res.data || []);
      if (!selectedCode && res.data?.length > 0) {
        const treeFirst = res.data.find((d) => d.is_tree) || res.data[0];
        setSelectedCode(treeFirst.code);
      }
    } catch {
      // handled globally
    } finally {
      setLoadingTypes(false);
    }
  }, [selectedCode]);

  const selectedType = useMemo(
    () => dictTypes.find((d) => d.code === selectedCode) || null,
    [dictTypes, selectedCode]
  );

  const loadItems = useCallback(async (typeCode: string, isTree: boolean) => {
    if (!typeCode) return;
    setLoadingItems(true);
    try {
      const res = await apiClient.get<DictItemOut[]>(
        `/iam-api/api/v1/dicts/items?type_code=${encodeURIComponent(typeCode)}&tree=${isTree}`,
        { operationName: 'GET /api/v1/dicts/items', dedupe: false }
      );
      setItems(res.data || []);
    } catch {
      // handled globally
    } finally {
      setLoadingItems(false);
    }
  }, []);

  useEffect(() => {
    void loadTypes();
  }, [loadTypes]);

  useEffect(() => {
    if (selectedType) {
      void loadItems(selectedType.code, selectedType.is_tree);
    }
  }, [selectedType, loadItems]);

  const flatItems = useMemo(() => {
    const flattened = selectedType?.is_tree
      ? flattenDictTree(items)
      : [...items]
          .sort((a, b) => (a.sort_order ?? 0) - (b.sort_order ?? 0))
          .map((i) => ({ ...i, _depth: 0 }));

    const q = itemKeyword.trim().toLowerCase();
    if (!q) return flattened;
    return flattened.filter(
      (i) => i.label.toLowerCase().includes(q) || i.value.toLowerCase().includes(q)
    );
  }, [items, selectedType?.is_tree, itemKeyword]);

  const filteredTypes = useMemo(() => {
    const q = typeSearch.trim().toLowerCase();
    if (!q) return dictTypes;
    return dictTypes.filter(
      (t) => t.name.toLowerCase().includes(q) || t.code.toLowerCase().includes(q)
    );
  }, [dictTypes, typeSearch]);

  const openTypeModal = (dt?: DictTypeOut) => {
    setEditingType(dt || null);
    setTCode(dt?.code || '');
    setTName(dt?.name || '');
    setTIsTree(dt?.is_tree || false);
    setTRemark(dt?.remark || '');
    setTypeModalOpen(true);
  };

  const handleSaveType = async (e: React.FormEvent) => {
    e.preventDefault();
    setSavingType(true);
    try {
      if (editingType) {
        const res = await apiClient.put<DictTypeOut>(
          `/iam-api/api/v1/dicts/types/${encodeURIComponent(editingType.id)}`,
          { name: tName.trim(), is_tree: tIsTree, remark: tRemark.trim() },
          { operationName: 'PUT /api/v1/dicts/types/{id}' }
        );
        notifySuccess(`已更新字典类型「${res.data.name}」`, res.traceId);
      } else {
        const res = await apiClient.post<DictTypeOut>(
          '/iam-api/api/v1/dicts/types',
          {
            code: tCode.trim(),
            name: tName.trim(),
            is_tree: tIsTree,
            status: 'ACTIVE',
            remark: tRemark.trim(),
          },
          { operationName: 'POST /api/v1/dicts/types' }
        );
        setSelectedCode(res.data.code);
        notifySuccess(`已新增字典类型「${res.data.name}」`, res.traceId);
      }
      setTypeModalOpen(false);
      await loadTypes();
      await refreshDicts();
    } catch {
      // handled globally
    } finally {
      setSavingType(false);
    }
  };

  const handleDeleteType = async (dt: DictTypeOut) => {
    if (!window.confirm(`确定删除字典类型「${dt.name} (${dt.code})」及其字典项吗？`)) return;
    try {
      const res = await apiClient.delete(`/iam-api/api/v1/dicts/types/${encodeURIComponent(dt.id)}`, {
        operationName: 'DELETE /api/v1/dicts/types/{id}',
      });
      notifySuccess(`已删除字典类型「${dt.name}」`, res.traceId);
      if (selectedCode === dt.code) setSelectedCode('');
      await loadTypes();
      await refreshDicts();
    } catch {
      // handled globally
    }
  };

  const openItemModal = useCallback((item?: DictItemOut, defaultParentId = '') => {
    setEditingItem(item || null);
    setIParentId(item?.parent_id || defaultParentId);
    setILabel(item?.label || '');
    setIValue(item?.value || '');
    setISort(String(item?.sort_order ?? 10));
    setIColor(item?.tag_color || 'blue');
    setIStatus(item?.status || 'ACTIVE');
    setIRemark(item?.remark || '');
    setItemModalOpen(true);
  }, []);

  const handleSaveItem = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedType) return;
    setSavingItem(true);
    try {
      const payload = {
        dict_type_code: selectedType.code,
        parent_id: selectedType.is_tree ? iParentId || null : null,
        label: iLabel.trim(),
        value: iValue.trim(),
        sort_order: Number(iSort) || 0,
        tag_color: iColor,
        status: iStatus,
        remark: iRemark.trim(),
      };
      if (editingItem) {
        const res = await apiClient.put<DictItemOut>(
          `/iam-api/api/v1/dicts/items/${encodeURIComponent(editingItem.id)}`,
          payload,
          { operationName: 'PUT /api/v1/dicts/items/{id}' }
        );
        notifySuccess(`已更新字典项「${res.data.label}」`, res.traceId);
      } else {
        const res = await apiClient.post<DictItemOut>('/iam-api/api/v1/dicts/items', payload, {
          operationName: 'POST /api/v1/dicts/items',
        });
        notifySuccess(`已新增字典项「${res.data.label}」`, res.traceId);
      }
      setItemModalOpen(false);
      await loadItems(selectedType.code, selectedType.is_tree);
      await refreshDicts();
    } catch {
      // handled globally
    } finally {
      setSavingItem(false);
    }
  };

  const handleDeleteItem = useCallback(
    async (item: DictItemOut) => {
      if (!selectedType) return;
      if (!window.confirm(`确定删除字典项「${item.label}」吗？`)) return;
      try {
        const res = await apiClient.delete(
          `/iam-api/api/v1/dicts/items/${encodeURIComponent(item.id)}`,
          { operationName: 'DELETE /api/v1/dicts/items/{id}' }
        );
        notifySuccess(`已删除字典项「${item.label}」`, res.traceId);
        await loadItems(selectedType.code, selectedType.is_tree);
        await refreshDicts();
      } catch {
        // handled globally
      }
    },
    [selectedType, notifySuccess, loadItems, refreshDicts]
  );

  const itemColumns: ProColumn<FlatTreeItem>[] = useMemo(
    () => [
      {
        key: 'label',
        title: selectedType?.is_tree ? '字典标签 (树形层级)' : '字典标签',
        render: (row) => (
          <div
            className="flex items-center gap-1.5"
            style={{ paddingLeft: `${row._depth * 20}px` }}
          >
            {row._depth > 0 && <span className="text-black/30">└─</span>}
            <StatusTag tone={(row.tag_color as TagTone) || 'default'}>{row.label}</StatusTag>
          </div>
        ),
        csvValue: (r) => r.label,
      },
      {
        key: 'value',
        title: '字典键值 (Value)',
        width: '170px',
        render: (row) => <code className="font-mono text-[12px] text-black/75">{row.value}</code>,
        csvValue: (r) => r.value,
      },
      {
        key: 'sort',
        title: '排序',
        width: '72px',
        align: 'center',
        render: (row) => <span className="font-mono text-[12px]">{row.sort_order}</span>,
        csvValue: (r) => String(r.sort_order),
      },
      {
        key: 'status',
        title: '状态',
        width: '90px',
        render: (row) => (
          <StatusTag tone={row.status === 'ACTIVE' ? 'green' : 'default'} dot>
            {row.status === 'ACTIVE' ? '正常' : '停用'}
          </StatusTag>
        ),
        csvValue: (r) => r.status,
      },
      {
        key: 'remark',
        title: '备注',
        render: (row) => <span className="text-[12px] text-black/55">{row.remark || '-'}</span>,
        csvValue: (r) => r.remark || '',
      },
      {
        key: 'actions',
        title: '操作',
        width: '180px',
        align: 'right',
        render: (row) => (
          <div className="inline-flex items-center gap-2 text-[12.5px]">
            {selectedType?.is_tree && (
              <>
                <button
                  type="button"
                  onClick={() => openItemModal(undefined, row.id)}
                  className="brand-text hover:underline"
                >
                  新增子项
                </button>
                <span className="text-black/15">|</span>
              </>
            )}
            <button
              type="button"
              onClick={() => openItemModal(row)}
              className="brand-text hover:underline"
            >
              编辑
            </button>
            <span className="text-black/15">|</span>
            <button
              type="button"
              onClick={() => void handleDeleteItem(row)}
              className="text-[#cf1322] hover:underline"
            >
              删除
            </button>
          </div>
        ),
      },
    ],
    [selectedType?.is_tree, openItemModal, handleDeleteItem]
  );

  const leftPanel = (
    <div className="ant-card p-3.5">
      <div className="mb-2.5 flex items-center justify-between">
        <span className="text-[13.5px] font-semibold text-black/88">字典类型列表</span>
        <Button
          variant="primary"
          size="sm"
          icon={<Plus className="h-3 w-3" />}
          onClick={() => openTypeModal()}
        >
          新增
        </Button>
      </div>

      <div className="relative mb-2.5">
        <Search className="pointer-events-none absolute top-2 left-2.5 h-3.5 w-3.5 text-black/40" />
        <input
          value={typeSearch}
          onChange={(e) => setTypeSearch(e.target.value)}
          placeholder="搜索字典名称或编码…"
          className="ant-input h-8 w-full pr-2.5 pl-8 text-[12.5px]"
        />
      </div>

      <div className="max-h-[540px] space-y-1 overflow-y-auto">
        {loadingTypes && dictTypes.length === 0 ? (
          <div className="py-8 text-center text-[12px] text-black/45">加载中…</div>
        ) : filteredTypes.length === 0 ? (
          <div className="py-8 text-center text-[12px] text-black/45">暂无字典类型</div>
        ) : (
          filteredTypes.map((dt) => {
            const active = dt.code === selectedCode;
            return (
              <div
                key={dt.id}
                className={`group rounded-[6px] border px-2.5 py-2 transition-colors ${
                  active
                    ? 'brand-soft-bg'
                    : 'border-transparent hover:border-[#f0f0f0] hover:bg-[#fafafa]'
                }`}
              >
                <button
                  type="button"
                  onClick={() => setSelectedCode(dt.code)}
                  className="flex w-full items-center justify-between gap-2 text-left"
                >
                  <div className="min-w-0">
                    <div className="flex items-center gap-1.5 text-[13px] font-medium">
                      {dt.is_tree ? (
                        <FolderTree className="h-3.5 w-3.5 shrink-0 text-[#722ed1]" />
                      ) : (
                        <BookOpen className="h-3.5 w-3.5 shrink-0 text-[#1677ff]" />
                      )}
                      <span className="truncate">{dt.name}</span>
                    </div>
                    <div className="mt-0.5 truncate font-mono text-[11px] opacity-60">
                      {dt.code}
                    </div>
                  </div>
                  <StatusTag tone={dt.is_tree ? 'purple' : 'default'} className="shrink-0 text-[10.5px]">
                    {dt.is_tree ? '树形' : '普通'}
                  </StatusTag>
                </button>
                <div className="mt-1.5 hidden items-center justify-end gap-2 text-[11.5px] group-hover:flex">
                  <button
                    type="button"
                    onClick={() => openTypeModal(dt)}
                    className="brand-text hover:underline"
                  >
                    编辑
                  </button>
                  <button
                    type="button"
                    onClick={() => void handleDeleteType(dt)}
                    className="text-[#cf1322] hover:underline"
                  >
                    删除
                  </button>
                </div>
              </div>
            );
          })
        )}
      </div>
    </div>
  );

  return (
    <>
      <SplitLayout
        left={leftPanel}
        right={
          <>
            <SearchCard
              onSearch={() => selectedType && void loadItems(selectedType.code, selectedType.is_tree)}
              onReset={() => setItemKeyword('')}
            >
              <div className="flex items-center gap-2">
                <label className="text-[13px] text-black/75" htmlFor="di-kw">
                  字典标签 / 键值:
                </label>
                <input
                  id="di-kw"
                  value={itemKeyword}
                  onChange={(e) => setItemKeyword(e.target.value)}
                  placeholder="搜索中文标签或键值"
                  className="ant-input h-8 w-52 px-2.5 text-[13px]"
                />
              </div>
            </SearchCard>

            <ProTable
              title={
                selectedType
                  ? `${selectedType.name} (${selectedType.code}) — ${selectedType.is_tree ? '树形字典项' : '字典项列表'}`
                  : '字典项列表'
              }
              subtitle={selectedType?.remark || '支持前后端统一字典翻译与标签配色'}
              columns={itemColumns}
              data={flatItems}
              rowKey={(r) => r.id}
              loading={loadingItems}
              onRefresh={() =>
                selectedType && void loadItems(selectedType.code, selectedType.is_tree)
              }
              exportFilename={`dict-${selectedType?.code || 'items'}`}
              toolbarLeft={
                <Button
                  variant="primary"
                  size="md"
                  disabled={!selectedType}
                  icon={<Plus className="h-3.5 w-3.5" />}
                  onClick={() => openItemModal()}
                >
                  新增字典项
                </Button>
              }
              ariaLabel="字典项管理表格"
            />
          </>
        }
      />

      {/* Dict Type Create/Edit Modal */}
      <ModalDialog
        open={typeModalOpen}
        onClose={() => setTypeModalOpen(false)}
        title={editingType ? '编辑字典类型' : '新增字典类型'}
      >
        <form onSubmit={handleSaveType} className="space-y-3.5 text-[13px]">
          <div>
            <label className="tian-required mb-1 block font-medium text-black/80" htmlFor="dt-code">
              字典编码
            </label>
            <input
              id="dt-code"
              required
              disabled={Boolean(editingType)}
              value={tCode}
              onChange={(e) => setTCode(e.target.value)}
              placeholder="例如 hazard_category"
              className="ant-input h-8.5 w-full px-3 font-mono text-[12.5px] disabled:bg-[#f5f5f5]"
            />
          </div>
          <div>
            <label className="tian-required mb-1 block font-medium text-black/80" htmlFor="dt-name">
              字典名称
            </label>
            <input
              id="dt-name"
              required
              value={tName}
              onChange={(e) => setTName(e.target.value)}
              placeholder="例如 隐患分类树"
              className="ant-input h-8.5 w-full px-3 text-[13px]"
            />
          </div>
          <label className="flex items-center gap-2 text-[13px] text-black/80">
            <input
              type="checkbox"
              checked={tIsTree}
              onChange={(e) => setTIsTree(e.target.checked)}
              className="h-4 w-4 rounded"
            />
            启用树形层级字典（支持多级父子分类）
          </label>
          <div>
            <label className="mb-1 block font-medium text-black/80" htmlFor="dt-rem">
              备注说明
            </label>
            <input
              id="dt-rem"
              value={tRemark}
              onChange={(e) => setTRemark(e.target.value)}
              className="ant-input h-8.5 w-full px-3 text-[13px]"
            />
          </div>
          <div className="flex justify-end gap-2 pt-2">
            <Button variant="default" size="md" onClick={() => setTypeModalOpen(false)}>
              取消
            </Button>
            <Button type="submit" variant="primary" size="md" loading={savingType}>
              {savingType ? '保存中…' : '保 存'}
            </Button>
          </div>
        </form>
      </ModalDialog>

      {/* Dict Item Create/Edit Modal */}
      <ModalDialog
        open={itemModalOpen}
        onClose={() => setItemModalOpen(false)}
        title={editingItem ? '编辑字典项' : '新增字典项'}
        subtitle={selectedType ? `${selectedType.name} (${selectedType.code})` : undefined}
      >
        <form onSubmit={handleSaveItem} className="space-y-3.5 text-[13px]">
          {selectedType?.is_tree && (
            <div>
              <label className="mb-1 block font-medium text-black/80" htmlFor="di-parent">
                上级父节点 (可选)
              </label>
              <select
                id="di-parent"
                value={iParentId}
                onChange={(e) => setIParentId(e.target.value)}
                className="ant-input h-8.5 w-full px-2.5 text-[13px]"
              >
                <option value="">(顶级分类节点)</option>
                {flatItems
                  .filter((it) => it.id !== editingItem?.id)
                  .map((it) => (
                    <option key={it.id} value={it.id}>
                      {'　'.repeat(it._depth)}
                      {it.label} ({it.value})
                    </option>
                  ))}
              </select>
            </div>
          )}

          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="tian-required mb-1 block font-medium text-black/80" htmlFor="di-lbl">
                中文显示标签
              </label>
              <input
                id="di-lbl"
                required
                autoFocus
                value={iLabel}
                onChange={(e) => setILabel(e.target.value)}
                placeholder="例如 法兰密封失效"
                className="ant-input h-8.5 w-full px-3 text-[13px]"
              />
            </div>
            <div>
              <label className="tian-required mb-1 block font-medium text-black/80" htmlFor="di-val">
                字典键值 (Value)
              </label>
              <input
                id="di-val"
                required
                value={iValue}
                onChange={(e) => setIValue(e.target.value)}
                placeholder="例如 flange_seal_leak"
                className="ant-input h-8.5 w-full px-3 font-mono text-[12.5px]"
              />
            </div>
          </div>

          <div className="grid grid-cols-3 gap-3">
            <div>
              <label className="mb-1 block font-medium text-black/80" htmlFor="di-col">
                标签配色
              </label>
              <select
                id="di-col"
                value={iColor}
                onChange={(e) => setIColor(e.target.value)}
                className="ant-input h-8.5 w-full px-2 text-[12.5px]"
              >
                {COLOR_OPTIONS.map((c) => (
                  <option key={c.value} value={c.value}>
                    {c.label}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label className="mb-1 block font-medium text-black/80" htmlFor="di-sort">
                排序号
              </label>
              <input
                id="di-sort"
                type="number"
                value={iSort}
                onChange={(e) => setISort(e.target.value)}
                className="ant-input h-8.5 w-full px-3 font-mono text-[12.5px]"
              />
            </div>
            <div>
              <label className="mb-1 block font-medium text-black/80" htmlFor="di-st">
                状态
              </label>
              <select
                id="di-st"
                value={iStatus}
                onChange={(e) => setIStatus(e.target.value)}
                className="ant-input h-8.5 w-full px-2 text-[12.5px]"
              >
                <option value="ACTIVE">正常</option>
                <option value="DISABLED">停用</option>
              </select>
            </div>
          </div>

          <div>
            <label className="mb-1 block font-medium text-black/80" htmlFor="di-rem">
              备注
            </label>
            <input
              id="di-rem"
              value={iRemark}
              onChange={(e) => setIRemark(e.target.value)}
              className="ant-input h-8.5 w-full px-3 text-[13px]"
            />
          </div>

          <div className="flex justify-end gap-2 pt-2">
            <Button variant="default" size="md" onClick={() => setItemModalOpen(false)}>
              取消
            </Button>
            <Button type="submit" variant="primary" size="md" loading={savingItem}>
              {savingItem ? '保存中…' : '保 存'}
            </Button>
          </div>
        </form>
      </ModalDialog>
    </>
  );
};
