import React, { useMemo, useState } from 'react';
import { ChevronDown, ChevronRight } from 'lucide-react';
import { StatusTag } from './StatusTag';
import type { MenuOut } from '../../types/api';

function collectSubtreeMenuIds(node: MenuOut): string[] {
  const ids = [node.id];
  if (node.children) {
    for (const c of node.children) {
      ids.push(...collectSubtreeMenuIds(c));
    }
  }
  return ids;
}

interface MenuCheckboxTreeProps {
  nodes: MenuOut[];
  checkedIds: string[];
  onChange: (nextIds: string[]) => void;
  maxHeightClass?: string;
}

/**
 * Reusable expandable Directory -> Menu -> Button checkbox tree
 * shared by Tenant Menu Ceiling & Role Menu Permission modals.
 */
export const MenuCheckboxTree: React.FC<MenuCheckboxTreeProps> = ({
  nodes,
  checkedIds,
  onChange,
  maxHeightClass = 'max-h-72',
}) => {
  const [collapsed, setCollapsed] = useState<Set<string>>(new Set());
  const checkedSet = useMemo(() => new Set(checkedIds), [checkedIds]);

  const toggleNode = (node: MenuOut) => {
    const subtree = collectSubtreeMenuIds(node);
    const allChecked = subtree.every((id) => checkedSet.has(id));
    const next = new Set(checkedIds);
    if (allChecked) {
      for (const id of subtree) next.delete(id);
    } else {
      for (const id of subtree) next.add(id);
    }
    onChange(Array.from(next));
  };

  const toggleExpand = (id: string) => {
    setCollapsed((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const renderNodes = (list: MenuOut[], depth: number) =>
    list.map((node) => {
      const kids = node.children || [];
      const hasKids = kids.length > 0;
      const isCollapsed = collapsed.has(node.id);
      const isChecked = checkedSet.has(node.id);
      const typeLabel =
        node.menu_type === 'DIR' ? '目录' : node.menu_type === 'BUTTON' ? '按钮' : '菜单';
      const typeTone =
        node.menu_type === 'DIR' ? 'purple' : node.menu_type === 'BUTTON' ? 'gold' : 'blue';

      return (
        <div key={node.id}>
          <div
            className="flex items-center gap-1.5 rounded px-1.5 py-1 hover:bg-[#f5f5f5]"
            style={{ paddingLeft: `${depth * 18 + 6}px` }}
          >
            {hasKids ? (
              <button
                type="button"
                aria-label={isCollapsed ? '展开子节点' : '收起子节点'}
                onClick={() => toggleExpand(node.id)}
                className="flex h-4.5 w-4.5 items-center justify-center rounded text-black/45 hover:bg-black/8"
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
            <label className="flex flex-1 cursor-pointer items-center gap-2 text-[12.5px]">
              <input
                type="checkbox"
                checked={isChecked}
                onChange={() => toggleNode(node)}
                className="h-3.5 w-3.5 rounded"
              />
              <span className="text-black/85">{node.title}</span>
              <StatusTag tone={typeTone} className="px-1 py-0 text-[10px]">
                {typeLabel}
              </StatusTag>
              {node.perm_code && (
                <code className="font-mono text-[10.5px] text-black/45">{node.perm_code}</code>
              )}
            </label>
          </div>
          {hasKids && !isCollapsed && renderNodes(kids, depth + 1)}
        </div>
      );
    });

  return (
    <div
      className={`${maxHeightClass} overflow-y-auto rounded-[6px] border border-[#e5e7eb] bg-[#fafafa]/50 p-2`}
    >
      {nodes.length === 0 ? (
        <div className="py-6 text-center text-[12px] text-black/45">暂无菜单树数据</div>
      ) : (
        renderNodes(nodes, 0)
      )}
    </div>
  );
};
