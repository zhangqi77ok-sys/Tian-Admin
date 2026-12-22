import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { ChevronDown, ChevronRight, Plus } from 'lucide-react';
import { ModalDialog } from '../components/ModalDialog';
import { Button } from '../components/ui/Button';
import { ProTable, type ProColumn } from '../components/ui/ProTable';
import { SearchCard } from '../components/ui/SearchCard';
import { StatusTag, type TagTone } from '../components/ui/StatusTag';
import { useApp } from '../context/AppContext';
import { apiClient } from '../lib/apiClient';
import type { MenuOut } from '../types/api';

interface FlatMenu extends MenuOut {
  _depth: number;
  _hasChildren: boolean;
}

const MENU_TYPE_META: Record<string, { label: string; tone: TagTone }> = {
  DIR: { label: '目录', tone: 'purple' },
  MENU: { label: '菜单', tone: 'blue' },
  BUTTON: { label: '按钮', tone: 'gold' },
};

export const MenuManagePage: React.FC = () => {
  const { notifySuccess, refreshMenus } = useApp();

  const [menuTree, setMenuTree] = useState<MenuOut[]>([]);
  const [loading, setLoading] = useState(false);
  const [keyword, setKeyword] = useState('');
  const [collapsedIds, setCollapsedIds] = useState<Set<string>>(new Set());

  // Create/Edit Modal
  const [modalOpen, setModalOpen] = useState(false);
  const [editing, setEditing] = useState<MenuOut | null>(null);
  const [mParentId, setMParentId] = useState('');
  const [mType, setMType] = useState<'DIR' | 'MENU' | 'BUTTON'>('MENU');
  const [mTitle, setMTitle] = useState('');
  const [mRouteKey, setMRouteKey] = useState('');
  const [mRoutePath, setMRoutePath] = useState('');
  const [mIcon, setMIcon] = useState('FileCheck2');
  const [mPermCode, setMPermCode] = useState('');
  const [mSort, setMSort] = useState('10');
  const [mVisible, setMVisible] = useState(true);
  const [saving, setSaving] = useState(false);

  const loadMenus = useCallback(async () => {
    setLoading(true);
    try {
      const res = await apiClient.get<MenuOut[]>('/iam-api/api/v1/menus?tree=true', {
        operationName: 'GET /api/v1/menus?tree=true',
        dedupe: false,
      });
      setMenuTree(res.data || []);
    } catch {
      // handled globally
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadMenus();
  }, [loadMenus]);

  const flatRows = useMemo(() => {
    const out: FlatMenu[] = [];
    const q = keyword.trim().toLowerCase();

    const walk = (nodes: MenuOut[], depth: number) => {
      const sorted = [...nodes].sort((a, b) => (a.sort_order ?? 0) - (b.sort_order ?? 0));
      for (const n of sorted) {
        const kids = n.children || [];
        const matchSelf =
          !q ||
          n.title.toLowerCase().includes(q) ||
          (n.perm_code || '').toLowerCase().includes(q) ||
          (n.route_path || '').toLowerCase().includes(q);
        if (matchSelf) {
          out.push({ ...n, _depth: depth, _hasChildren: kids.length > 0 });
        }
        if (kids.length > 0 && (q || !collapsedIds.has(n.id))) {
          walk(kids, depth + 1);
        }
      }
    };
    walk(menuTree, 0);
    return out;
  }, [menuTree, keyword, collapsedIds]);

  const allFlatOptions = useMemo(() => {
    const out: { id: string; title: string; depth: number }[] = [];
    const walk = (nodes: MenuOut[], depth: number) => {
      for (const n of nodes) {
        if (n.menu_type !== 'BUTTON') {
          out.push({ id: n.id, title: n.title, depth });
        }
        if (n.children?.length) walk(n.children, depth + 1);
      }
    };
    walk(menuTree, 0);
    return out;
  }, [menuTree]);

  const toggleExpand = useCallback((id: string) => {
    setCollapsedIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }, []);

  const openModal = useCallback((menu?: MenuOut, defaultParentId = '') => {
    setEditing(menu || null);
    setMParentId(menu?.parent_id || defaultParentId);
    setMType((menu?.menu_type as 'DIR' | 'MENU' | 'BUTTON') || 'MENU');
    setMTitle(menu?.title || '');
    setMRouteKey(menu?.route_key || '');
    setMRoutePath(menu?.route_path || '');
    setMIcon(menu?.icon || 'Settings2');
    setMPermCode(menu?.perm_code || '');
    setMSort(String(menu?.sort_order ?? 10));
    setMVisible(menu?.visible ?? true);
    setModalOpen(true);
  }, []);

  const handleToggleVisibility = useCallback(
    async (menu: MenuOut) => {
      try {
        const res = await apiClient.put<MenuOut>(
          `/iam-api/api/v1/menus/${encodeURIComponent(menu.id)}`,
          { visible: !menu.visible },
          { operationName: 'PUT /api/v1/menus/{id} (visibility)' }
        );
        notifySuccess(`已更新菜单「${menu.title}」可见状态`, res.traceId);
        await loadMenus();
        await refreshMenus();
      } catch {
        // handled globally
      }
    },
    [notifySuccess, loadMenus, refreshMenus]
  );

  const handleDelete = useCallback(
    async (menu: MenuOut) => {
      if (!window.confirm(`确定删除菜单「${menu.title}」吗？`)) return;
      try {
        const res = await apiClient.delete(`/iam-api/api/v1/menus/${encodeURIComponent(menu.id)}`, {
          operationName: 'DELETE /api/v1/menus/{id}',
        });
        notifySuccess(`已删除菜单「${menu.title}」`, res.traceId);
        await loadMenus();
        await refreshMenus();
      } catch {
        // handled globally
      }
    },
    [notifySuccess, loadMenus, refreshMenus]
  );

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    try {
      const payload = {
        parent_id: mParentId || null,
        menu_type: mType,
        title: mTitle.trim(),
        route_key: mRouteKey.trim() || null,
        route_path: mRoutePath.trim() || null,
        icon: mIcon.trim() || null,
        perm_code: mPermCode.trim() || null,
        sort_order: Number(mSort) || 0,
        visible: mVisible,
        status: 'ACTIVE',
      };
      if (editing) {
        const res = await apiClient.put<MenuOut>(
          `/iam-api/api/v1/menus/${encodeURIComponent(editing.id)}`,
          payload,
          { operationName: 'PUT /api/v1/menus/{id}' }
        );
        notifySuccess(`已更新菜单「${res.data.title}」`, res.traceId);
      } else {
        const res = await apiClient.post<MenuOut>('/iam-api/api/v1/menus', payload, {
          operationName: 'POST /api/v1/menus',
        });
        notifySuccess(`已新增菜单「${res.data.title}」`, res.traceId);
      }
      setModalOpen(false);
      await loadMenus();
      await refreshMenus();
    } catch {
      // handled globally
    } finally {
      setSaving(false);
    }
  };

  const columns: ProColumn<FlatMenu>[] = useMemo(
    () => [
      {
        key: 'title',
        title: '菜单名称',
        render: (row) => {
          const isCollapsed = collapsedIds.has(row.id);
          return (
            <div
              className="flex items-center gap-1.5"
              style={{ paddingLeft: `${row._depth * 20}px` }}
            >
              {row._hasChildren ? (
                <button
                  type="button"
                  onClick={() => toggleExpand(row.id)}
                  aria-label="展开或收起子菜单"
                  className="rounded p-0.5 text-black/45 hover:bg-black/5"
                >
                  {isCollapsed ? (
                    <ChevronRight className="h-3.5 w-3.5" />
                  ) : (
                    <ChevronDown className="h-3.5 w-3.5" />
                  )}
                </button>
              ) : (
                <span className="inline-block w-4.5" />
              )}
              <span className="font-medium text-black/88">{row.title}</span>
            </div>
          );
        },
        csvValue: (r) => r.title,
      },
      {
        key: 'type',
        title: '类型',
        width: '80px',
        render: (row) => {
          const meta = MENU_TYPE_META[row.menu_type] || {
            label: row.menu_type,
            tone: 'default' as TagTone,
          };
          return <StatusTag tone={meta.tone}>{meta.label}</StatusTag>;
        },
        csvValue: (r) => r.menu_type,
      },
      {
        key: 'route',
        title: '路由标识 / 路径',
        render: (row) => (
          <div className="font-mono text-[12px] text-black/65">
            {row.menu_type === 'BUTTON' ? '-' : row.route_path || row.route_key || '-'}
          </div>
        ),
        csvValue: (r) => r.route_path || r.route_key || '',
      },
      {
        key: 'perm',
        title: '权限标识',
        render: (row) =>
          row.perm_code ? (
            <StatusTag tone={row.menu_type === 'BUTTON' ? 'purple' : 'cyan'} mono>
              {row.perm_code}
            </StatusTag>
          ) : (
            <span className="text-[12px] text-black/35">-</span>
          ),
        csvValue: (r) => r.perm_code || '',
      },
      {
        key: 'sort',
        title: '排序',
        width: '70px',
        align: 'center',
        render: (row) => <span className="font-mono text-[12px]">{row.sort_order}</span>,
        csvValue: (r) => String(r.sort_order),
      },
      {
        key: 'visible',
        title: '显示状态',
        width: '100px',
        render: (row) => (
          <button
            type="button"
            onClick={() => void handleToggleVisibility(row)}
            className="hover:opacity-80"
          >
            <StatusTag tone={row.visible ? 'green' : 'default'} dot>
              {row.visible ? '显示' : '隐藏'}
            </StatusTag>
          </button>
        ),
        csvValue: (r) => (r.visible ? '显示' : '隐藏'),
      },
      {
        key: 'actions',
        title: '操作',
        width: '205px',
        align: 'right',
        render: (row) => (
          <div className="inline-flex items-center gap-2 text-[12.5px] whitespace-nowrap">
            {row.menu_type === 'DIR' && (
              <>
                <button
                  type="button"
                  onClick={() => {
                    openModal(undefined, row.id);
                    setMType('MENU');
                  }}
                  className="brand-text hover:underline"
                >
                  + 新增菜单
                </button>
                <span className="text-black/15">|</span>
              </>
            )}
            {row.menu_type === 'MENU' && (
              <>
                <button
                  type="button"
                  onClick={() => {
                    openModal(undefined, row.id);
                    setMType('BUTTON');
                  }}
                  className="text-[#722ed1] hover:underline"
                >
                  + 新增按钮
                </button>
                <span className="text-black/15">|</span>
              </>
            )}
            <button
              type="button"
              onClick={() => openModal(row)}
              className="brand-text hover:underline"
            >
              编辑
            </button>
            <span className="text-black/15">|</span>
            <button
              type="button"
              onClick={() => void handleDelete(row)}
              className="text-[#cf1322] hover:underline"
            >
              删除
            </button>
          </div>
        ),
      },
    ],
    [collapsedIds, toggleExpand, handleToggleVisibility, openModal, handleDelete]
  );

  return (
    <div className="space-y-3.5">
      <SearchCard onSearch={() => void loadMenus()} onReset={() => setKeyword('')}>
        <div className="flex items-center gap-2">
          <label className="text-[13px] text-black/75" htmlFor="mn-kw">
            菜单名称 / 权限标识:
          </label>
          <input
            id="mn-kw"
            value={keyword}
            onChange={(e) => setKeyword(e.target.value)}
            placeholder="搜索菜单标题、路由或权限码"
            className="ant-input h-8 w-60 px-2.5 text-[13px]"
          />
        </div>
      </SearchCard>

      <ProTable
        title="系统菜单与按钮权限树"
        subtitle="支持目录、菜单、按钮三级权限配置，保存后实时同步左侧导航栏"
        columns={columns}
        data={flatRows}
        rowKey={(r) => r.id}
        loading={loading}
        defaultPageSize={50}
        onRefresh={() => void loadMenus()}
        exportFilename="ehs-menus"
        toolbarLeft={
          <Button
            variant="primary"
            size="md"
            icon={<Plus className="h-3.5 w-3.5" />}
            onClick={() => openModal()}
          >
            新增菜单
          </Button>
        }
        ariaLabel="菜单管理树形表格"
      />

      <ModalDialog
        open={modalOpen}
        onClose={() => setModalOpen(false)}
        title={editing ? '编辑菜单节点' : '新增菜单节点'}
      >
        <form onSubmit={handleSave} className="space-y-3.5 text-[13px]">
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="mb-1 block font-medium text-black/80" htmlFor="m-par">
                上级目录/菜单
              </label>
              <select
                id="m-par"
                value={mParentId}
                onChange={(e) => setMParentId(e.target.value)}
                className="ant-input h-8.5 w-full px-2.5 text-[13px]"
              >
                <option value="">(顶级目录)</option>
                {allFlatOptions
                  .filter((o) => o.id !== editing?.id)
                  .map((o) => (
                    <option key={o.id} value={o.id}>
                      {'　'.repeat(o.depth)}
                      {o.title}
                    </option>
                  ))}
              </select>
            </div>
            <div>
              <label className="tian-required mb-1 block font-medium text-black/80" htmlFor="m-tp">
                节点类型
              </label>
              <select
                id="m-tp"
                value={mType}
                onChange={(e) => setMType(e.target.value as 'DIR' | 'MENU' | 'BUTTON')}
                className="ant-input h-8.5 w-full px-2.5 text-[13px]"
              >
                <option value="DIR">目录 (DIR)</option>
                <option value="MENU">菜单 (MENU)</option>
                <option value="BUTTON">按钮 (BUTTON)</option>
              </select>
            </div>
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="tian-required mb-1 block font-medium text-black/80" htmlFor="m-title">
                菜单标题
              </label>
              <input
                id="m-title"
                required
                autoFocus
                value={mTitle}
                onChange={(e) => setMTitle(e.target.value)}
                className="ant-input h-8.5 w-full px-3 text-[13px]"
              />
            </div>
            <div>
              <label className="mb-1 block font-medium text-black/80" htmlFor="m-sort">
                排序号
              </label>
              <input
                id="m-sort"
                type="number"
                value={mSort}
                onChange={(e) => setMSort(e.target.value)}
                className="ant-input h-8.5 w-full px-3 font-mono text-[12.5px]"
              />
            </div>
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div>
              <label
                className={`${mType === 'MENU' ? 'tian-required ' : ''}mb-1 block font-medium text-black/80`}
                htmlFor="m-rk"
              >
                路由 Key (前端映射)
              </label>
              <input
                id="m-rk"
                value={mRouteKey}
                onChange={(e) => setMRouteKey(e.target.value)}
                placeholder="例如 hazards / dicts"
                className="ant-input h-8.5 w-full px-3 font-mono text-[12.5px]"
              />
            </div>
            <div>
              <label className="mb-1 block font-medium text-black/80" htmlFor="m-rp">
                路由路径
              </label>
              <input
                id="m-rp"
                value={mRoutePath}
                onChange={(e) => setMRoutePath(e.target.value)}
                placeholder="例如 /system/dicts"
                className="ant-input h-8.5 w-full px-3 font-mono text-[12.5px]"
              />
            </div>
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="mb-1 block font-medium text-black/80" htmlFor="m-perm">
                权限编码
              </label>
              <input
                id="m-perm"
                value={mPermCode}
                onChange={(e) => setMPermCode(e.target.value)}
                placeholder="例如 ehs:hazard:create"
                className="ant-input h-8.5 w-full px-3 font-mono text-[12.5px]"
              />
            </div>
            <div>
              <label className="mb-1 block font-medium text-black/80" htmlFor="m-ic">
                图标名称
              </label>
              <input
                id="m-ic"
                value={mIcon}
                onChange={(e) => setMIcon(e.target.value)}
                placeholder="例如 Settings2 / ShieldCheck"
                className="ant-input h-8.5 w-full px-3 font-mono text-[12.5px]"
              />
            </div>
          </div>

          <label className="flex items-center gap-2 text-[13px] text-black/80">
            <input
              type="checkbox"
              checked={mVisible}
              onChange={(e) => setMVisible(e.target.checked)}
              className="h-4 w-4 rounded"
            />
            在侧边导航栏中显示此菜单
          </label>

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
    </div>
  );
};
