import React, { useMemo, useState } from 'react';
import {
  Building2,
  ChevronDown,
  ChevronRight,
  Factory,
  GitBranch,
  Search,
} from 'lucide-react';
import type { TenantOut } from '../../types/api';

interface TenantTreeNode {
  item: TenantOut;
  children: TenantTreeNode[];
}

export interface IndentedTenantOption {
  id: string;
  label: string;
  name: string;
  depth: number;
  tenant: TenantOut;
}

function buildTenantTree(items: TenantOut[]): TenantTreeNode[] {
  const byId = new Map<string, TenantTreeNode>();
  for (const item of items) {
    byId.set(item.id, { item, children: [] });
  }
  const roots: TenantTreeNode[] = [];
  for (const item of items) {
    const node = byId.get(item.id)!;
    if (item.parent_id && byId.has(item.parent_id)) {
      byId.get(item.parent_id)!.children.push(node);
    } else {
      roots.push(node);
    }
  }
  return roots;
}

/**
 * Helper for `<select>` dropdowns in modals: returns tenants in tree order with visual indent.
 */
export function buildIndentedTenantOptions(tenants: TenantOut[]): IndentedTenantOption[] {
  const roots = buildTenantTree(tenants);
  const out: IndentedTenantOption[] = [];
  const walk = (nodes: TenantTreeNode[], depth: number) => {
    for (const node of nodes) {
      const prefix = depth === 0 ? '' : `${'　'.repeat(depth)}└ `;
      out.push({
        id: node.item.id,
        label: `${prefix}${node.item.name}`,
        name: node.item.name,
        depth,
        tenant: node.item,
      });
      if (node.children.length > 0) {
        walk(node.children, depth + 1);
      }
    }
  };
  walk(roots, 0);
  return out;
}

interface TenantTreeProps {
  tenants: TenantOut[];
  selectedId: string;
  onSelect: (tenantId: string) => void;
  title?: string;
  showAllOption?: boolean;
  allLabel?: string;
  allCount?: number;
  counts?: Map<string, number>;
  sessionRootTenantId?: string | null;
  searchPlaceholder?: string;
  maxHeightClass?: string;
}

/**
 * Reusable collapsible, searchable hierarchical Tenant Tree (`GROUP -> SUBSIDIARY -> PLANT`)
 * with vertical guide lines, expand/collapse chevrons, node icons, and optional count badges.
 */
export const TenantTree: React.FC<TenantTreeProps> = ({
  tenants,
  selectedId,
  onSelect,
  title = '组织架构树',
  showAllOption = false,
  allLabel = '全部租户',
  allCount,
  counts,
  sessionRootTenantId,
  searchPlaceholder = '搜索集团 / 子公司 / 厂区…',
  maxHeightClass = 'max-h-[540px]',
}) => {
  const [query, setQuery] = useState('');
  const [collapsedIds, setCollapsedIds] = useState<Set<string>>(new Set());

  const filteredTenants = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return tenants;
    const byId = new Map<string, TenantOut>();
    for (const t of tenants) byId.set(t.id, t);

    const included = new Set<string>();
    for (const t of tenants) {
      if (t.name.toLowerCase().includes(q) || t.code.toLowerCase().includes(q)) {
        let cur: TenantOut | undefined = t;
        while (cur && !included.has(cur.id)) {
          included.add(cur.id);
          cur = cur.parent_id ? byId.get(cur.parent_id) : undefined;
        }
      }
    }
    return tenants.filter((t) => included.has(t.id));
  }, [tenants, query]);

  const roots = useMemo(() => buildTenantTree(filteredTenants), [filteredTenants]);

  const toggleCollapse = (id: string, e: React.MouseEvent) => {
    e.stopPropagation();
    setCollapsedIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const renderNode = (node: TenantTreeNode, depth: number) => {
    const t = node.item;
    const active = t.id === selectedId;
    const hasKids = node.children.length > 0;
    const isCollapsed = !query.trim() && collapsedIds.has(t.id);
    const count = counts?.get(t.id);
    const isForeignGroup = Boolean(
      sessionRootTenantId && !t.is_platform && sessionRootTenantId !== t.root_tenant_id
    );

    return (
      <div key={t.id}>
        <div
          className={`cv-row group flex w-full items-center justify-between gap-1 rounded-[5px] py-1.5 pr-2 text-[13px] transition-colors ${
            active ? 'brand-soft-bg font-semibold' : 'text-black/80 hover:bg-[#f5f5f5]'
          }`}
          style={{ paddingLeft: `${depth * 4 + 4}px` }}
        >
          <div className="flex min-w-0 flex-1 items-center gap-0.5">
            {hasKids ? (
              <button
                type="button"
                aria-label={isCollapsed ? '展开下级' : '收起下级'}
                onClick={(e) => toggleCollapse(t.id, e)}
                className="flex h-5 w-5 shrink-0 items-center justify-center rounded text-black/40 hover:bg-black/8 hover:text-black/75"
              >
                {isCollapsed ? (
                  <ChevronRight className="h-3.5 w-3.5" />
                ) : (
                  <ChevronDown className="h-3.5 w-3.5" />
                )}
              </button>
            ) : (
              <span className="inline-block h-5 w-5 shrink-0" />
            )}
            <button
              type="button"
              onClick={() => onSelect(t.id)}
              className="flex min-w-0 flex-1 items-center gap-1.5 text-left"
            >
              {t.is_platform || t.tenant_type === 'GROUP' ? (
                <Building2 className="h-3.5 w-3.5 shrink-0 text-[#722ed1]" />
              ) : t.tenant_type === 'SUBSIDIARY' ? (
                <GitBranch className="h-3.5 w-3.5 shrink-0 text-[#1677ff]" />
              ) : (
                <Factory className="h-3.5 w-3.5 shrink-0 text-[#52c41a]" />
              )}
              <span className="truncate">{t.name}</span>
            </button>
          </div>

          <div className="flex shrink-0 items-center gap-1">
            {isForeignGroup && (
              <span className="rounded bg-[#fff2f0] px-1.5 py-0.5 text-[10px] font-medium text-[#cf1322]">
                异集团
              </span>
            )}
            {count !== undefined && (
              <span
                className={`rounded-full px-1.5 py-0.2 font-mono text-[10.5px] ${
                  active ? 'bg-white/80 text-current' : 'bg-black/5 text-black/50'
                }`}
              >
                {count}
              </span>
            )}
          </div>
        </div>

        {hasKids && !isCollapsed && (
          <div className="ml-3.5 border-l border-[#e8e8e8] pl-1.5">
            {node.children.map((child) => renderNode(child, depth + 1))}
          </div>
        )}
      </div>
    );
  };

  return (
    <div className="ant-card p-3.5">
      <div className="mb-2.5 flex items-center justify-between">
        <span className="text-[13.5px] font-semibold text-black/88">{title}</span>
        {selectedId && (
          <button
            type="button"
            onClick={() => onSelect('')}
            className="brand-text text-[12px] hover:underline"
          >
            显示全部
          </button>
        )}
      </div>

      <div className="relative mb-2.5">
        <Search className="pointer-events-none absolute top-2 left-2.5 h-3.5 w-3.5 text-black/40" />
        <input
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder={searchPlaceholder}
          aria-label="筛选组织架构树"
          className="ant-input h-8 w-full pr-2.5 pl-8 text-[12.5px]"
        />
      </div>

      <div className={`${maxHeightClass} space-y-0.5 overflow-y-auto pr-0.5`}>
        {showAllOption && (
          <button
            type="button"
            onClick={() => onSelect('')}
            className={`mb-1 flex w-full items-center justify-between rounded-[5px] px-2.5 py-1.5 text-left text-[13px] transition-colors ${
              !selectedId ? 'brand-soft-bg font-semibold' : 'text-black/75 hover:bg-[#f5f5f5]'
            }`}
          >
            <span>{allLabel}</span>
            {allCount !== undefined && (
              <span className="rounded-full bg-black/5 px-1.5 font-mono text-[10.5px] text-black/55">
                {allCount}
              </span>
            )}
          </button>
        )}

        {roots.length === 0 ? (
          <div className="py-6 text-center text-[12px] text-black/45">暂无匹配单位</div>
        ) : (
          roots.map((root) => renderNode(root, 0))
        )}
      </div>
    </div>
  );
};
