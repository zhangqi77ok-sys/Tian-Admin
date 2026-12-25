import React, { useEffect, useMemo, useState } from 'react';
import {
  Activity,
  AlertTriangle,
  BookOpen,
  Bot,
  Boxes,
  Briefcase,
  Building2,
  CheckSquare,
  ChevronDown,
  Clock,
  Cpu,
  Database,
  FileCheck2,
  FileSpreadsheet,
  Flame,
  FlaskConical,
  GitBranch,
  GitCompareArrows,
  HardDrive,
  KeyRound,
  Layers,
  LayoutDashboard,
  ListTree,
  MapPin,
  Puzzle,
  Scale,
  Settings2,
  ShieldCheck,
  ShieldHalf,
  Sparkles,
  Trees,
  Users,
  Waypoints,
} from 'lucide-react';
import {
  ALL_ROUTES,
  MENU_GROUPS,
  isValidRouteId,
  type MenuGroup,
  type MenuLeaf,
} from '../config/menu';
import { useApp } from '../context/AppContext';
import type { MenuOut, RouteId } from '../types/api';

const ICON_MAP: Record<string, React.ComponentType<{ className?: string }>> = {
  LayoutDashboard,
  Layers,
  Clock,
  Database,
  Puzzle,
  Sparkles,
  Settings2,
  Building2,
  Boxes,
  Cpu,
  CheckSquare,
  FileSpreadsheet,
  GitBranch,
  MapPin,
  Briefcase,
  Users,
  ShieldCheck,
  Trees,
  ListTree,
  BookOpen,
  HardDrive,
  KeyRound,
  Scale,
  GitCompareArrows,
  FlaskConical,
  Flame,
  AlertTriangle,
  Bot,
  Activity,
  Waypoints,
  FileCheck2,
};

function renderMenuIcon(name?: string | null, className = 'h-4 w-4 shrink-0') {
  const Icon = (name && ICON_MAP[name]) || LayoutDashboard;
  return <Icon className={className} />;
}

// 兼容历史数据库菜单 route_key 别名，防止路由键名微调导致侧边栏菜单静默丢失
const ROUTE_KEY_ALIASES: Record<string, RouteId> = {
  org: 'org-grids',
  governance: 'sod-delegations',
  audit: 'audit-logs',
};

function resolveRouteKey(raw: string | null | undefined): RouteId | null {
  if (!raw) return null;
  if (isValidRouteId(raw)) return raw;
  return ROUTE_KEY_ALIASES[raw] ?? null;
}

/**
 * Convert backend `GET /api/v1/menus/my-tree` items into our Sidebar MenuGroup structure.
 */
function buildGroupsFromBackend(menus: MenuOut[]): MenuGroup[] {
  const groups: MenuGroup[] = [];
  const sorted = [...menus].sort((a, b) => (a.sort_order ?? 0) - (b.sort_order ?? 0));

  for (const node of sorted) {
    if (node.visible === false || node.status === 'DISABLED' || node.menu_type === 'BUTTON') {
      continue;
    }

    const topRoute = node.menu_type === 'MENU' ? resolveRouteKey(node.route_key) : null;
    if (topRoute) {
      const staticMeta = ALL_ROUTES[topRoute];
      if (!staticMeta) continue;
      groups.push({
        id: node.id,
        label: node.title || staticMeta.label,
        icon: node.icon || staticMeta.icon,
        routeId: topRoute,
      });
      continue;
    }

    if (node.menu_type === 'DIR') {
      const childLeaves: MenuLeaf[] = [];
      const kids = [...(node.children || [])].sort(
        (a, b) => (a.sort_order ?? 0) - (b.sort_order ?? 0)
      );
      for (const child of kids) {
        if (
          child.visible === false ||
          child.status === 'DISABLED' ||
          child.menu_type === 'BUTTON'
        ) {
          continue;
        }
        const childRoute = resolveRouteKey(child.route_key);
        if (childRoute) {
          const meta = ALL_ROUTES[childRoute];
          if (!meta) continue;
          childLeaves.push({
            ...meta,
            label: child.title || meta.label,
            icon: child.icon || meta.icon,
            groupId: node.id,
            groupLabel: node.title || meta.groupLabel,
          });
        }
      }
      if (childLeaves.length > 0) {
        groups.push({
          id: node.id,
          label: node.title,
          icon: node.icon || 'Settings2',
          children: childLeaves,
        });
      }
    }
  }
  return groups;
}

/**
 * Collapsible Multi-Level Sidebar Menu driven by backend `/api/v1/menus/my-tree`.
 */
export const Sidebar: React.FC = () => {
  const { activeRoute, navigate, sidebarCollapsed, themeSettings, requestLogs, authorizedMenus } =
    useApp();
  const isDark = themeSettings.sidebarTheme === 'dark';

  const menuGroups = useMemo(() => {
    if (authorizedMenus.length > 0) {
      const dynamicGroups = buildGroupsFromBackend(authorizedMenus);
      if (dynamicGroups.length > 0) return dynamicGroups;
    }
    return MENU_GROUPS;
  }, [authorizedMenus]);

  const [expandedGroups, setExpandedGroups] = useState<string[]>([]);
  const [hoveredGroupId, setHoveredGroupId] = useState<string | null>(null);

  const errorCount = requestLogs.filter((r) => !r.ok).length;

  // Ensure all top groups default expanded once menuGroups load, and auto-expand active parent
  useEffect(() => {
    setExpandedGroups((prev) => {
      if (prev.length === 0) {
        return menuGroups.filter((g) => g.children && g.children.length > 0).map((g) => g.id);
      }
      const activeParent = menuGroups.find((g) => g.children?.some((c) => c.id === activeRoute));
      if (activeParent && !prev.includes(activeParent.id)) {
        return [...prev, activeParent.id];
      }
      return prev;
    });
  }, [menuGroups, activeRoute]);

  const toggleGroup = (groupId: string) => {
    setExpandedGroups((prev) =>
      prev.includes(groupId) ? prev.filter((id) => id !== groupId) : [...prev, groupId]
    );
  };

  const renderGroup = (group: MenuGroup) => {
    if (group.routeId) {
      const active = activeRoute === group.routeId;
      return (
        <button
          key={group.id}
          type="button"
          title={sidebarCollapsed ? group.label : undefined}
          onClick={() => navigate(group.routeId!)}
          className={`mx-2 mb-1 flex h-10 w-[calc(100%-16px)] items-center rounded-[6px] px-3 text-[13.5px] transition-all ${
            sidebarCollapsed ? 'justify-center px-0' : 'gap-2.5'
          } ${
            active
              ? isDark
                ? 'font-medium text-white shadow-xs'
                : 'brand-soft-bg font-medium'
              : isDark
                ? 'text-white/70 hover:bg-white/6 hover:text-white'
                : 'text-black/75 hover:bg-[#f5f5f5] hover:text-black'
          }`}
          style={active && isDark ? { backgroundColor: 'var(--brand-primary)' } : undefined}
        >
          {renderMenuIcon(group.icon)}
          {!sidebarCollapsed && <span className="truncate">{group.label}</span>}
        </button>
      );
    }

    const children = group.children || [];
    const hasActiveChild = children.some((c) => c.id === activeRoute);
    const isOpen = expandedGroups.includes(group.id);

    return (
      <div
        key={group.id}
        className="relative"
        onMouseEnter={() => sidebarCollapsed && setHoveredGroupId(group.id)}
        onMouseLeave={() => sidebarCollapsed && setHoveredGroupId(null)}
      >
        <button
          type="button"
          onClick={() => {
            if (sidebarCollapsed) {
              if (children[0]) navigate(children[0].id);
            } else {
              toggleGroup(group.id);
            }
          }}
          className={`mx-2 mb-0.5 flex h-10 w-[calc(100%-16px)] items-center rounded-[6px] px-3 text-[13.5px] transition-colors ${
            sidebarCollapsed ? 'justify-center px-0' : 'justify-between'
          } ${
            hasActiveChild
              ? isDark
                ? 'font-medium text-white'
                : 'brand-text font-medium'
              : isDark
                ? 'text-white/70 hover:text-white'
                : 'text-black/75 hover:bg-[#f5f5f5] hover:text-black'
          }`}
        >
          <span className="flex items-center gap-2.5 truncate">
            {renderMenuIcon(group.icon)}
            {!sidebarCollapsed && <span className="truncate">{group.label}</span>}
          </span>
          {!sidebarCollapsed && (
            <ChevronDown
              className={`h-3.5 w-3.5 shrink-0 opacity-60 transition-transform duration-150 ${
                isOpen ? 'rotate-180' : ''
              }`}
            />
          )}
        </button>

        {!sidebarCollapsed && isOpen && (
          <div className={isDark ? 'mb-1 bg-[#000c17]/70 py-1' : 'mb-1 py-0.5'}>
            {children.map((leaf) => {
              const active = activeRoute === leaf.id;
              return (
                <button
                  key={leaf.id}
                  type="button"
                  onClick={() => navigate(leaf.id)}
                  aria-current={active ? 'page' : undefined}
                  className={`mx-2 my-0.5 flex h-9 w-[calc(100%-16px)] items-center justify-between rounded-[6px] pr-3 pl-8 text-[13px] transition-all ${
                    active
                      ? isDark
                        ? 'font-medium text-white'
                        : 'brand-soft-bg font-medium'
                      : isDark
                        ? 'text-white/65 hover:bg-white/6 hover:text-white'
                        : 'text-black/70 hover:bg-[#f5f5f5] hover:text-black'
                  }`}
                  style={
                    active && isDark ? { backgroundColor: 'var(--brand-primary)' } : undefined
                  }
                >
                  <span className="flex items-center gap-2 truncate">
                    {renderMenuIcon(leaf.icon, 'h-3.5 w-3.5 shrink-0 opacity-85')}
                    <span className="truncate">{leaf.label}</span>
                  </span>
                  {leaf.id === 'traces' && errorCount > 0 && (
                    <span className="rounded-full bg-[#ff4d4f] px-1.5 py-0.2 font-mono text-[10px] font-semibold text-white">
                      {errorCount}
                    </span>
                  )}
                </button>
              );
            })}
          </div>
        )}

        {sidebarCollapsed && hoveredGroupId === group.id && (
          <div
            className={`absolute top-0 left-full z-40 ml-1 w-44 rounded-[6px] border py-1.5 shadow-xl ${
              isDark
                ? 'border-white/10 bg-[#001529] text-white'
                : 'border-[#f0f0f0] bg-white text-black/85'
            }`}
          >
            <div
              className={`border-b px-3 pb-1.5 text-[11px] font-semibold ${
                isDark ? 'border-white/10 text-white/50' : 'border-[#f0f0f0] text-black/45'
              }`}
            >
              {group.label}
            </div>
            <div className="pt-1">
              {children.map((leaf) => {
                const active = activeRoute === leaf.id;
                return (
                  <button
                    key={leaf.id}
                    type="button"
                    onClick={() => {
                      navigate(leaf.id);
                      setHoveredGroupId(null);
                    }}
                    className={`flex w-full items-center gap-2 px-3 py-2 text-left text-[12.5px] transition-colors ${
                      active
                        ? isDark
                          ? 'font-medium text-white'
                          : 'brand-soft-bg font-medium'
                        : isDark
                          ? 'text-white/75 hover:bg-white/10 hover:text-white'
                          : 'text-black/75 hover:bg-[#f5f5f5]'
                    }`}
                    style={
                      active && isDark ? { backgroundColor: 'var(--brand-primary)' } : undefined
                    }
                  >
                    {renderMenuIcon(leaf.icon, 'h-3.5 w-3.5 shrink-0')}
                    <span className="truncate">{leaf.label}</span>
                  </button>
                );
              })}
            </div>
          </div>
        )}
      </div>
    );
  };

  return (
    <aside
      className={`flex shrink-0 flex-col transition-all duration-200 ${
        sidebarCollapsed ? 'w-16' : 'w-[220px]'
      } ${
        isDark
          ? 'bg-[#001529] text-white shadow-[2px_0_8px_rgba(0,21,41,0.18)]'
          : 'border-r border-[#eceef2] bg-white text-black/85 shadow-[1px_0_4px_rgba(0,0,0,0.03)]'
      }`}
    >
      <button
        type="button"
        onClick={() => navigate('dashboard')}
        className={`flex h-[50px] shrink-0 items-center border-b px-4 transition-colors ${
          sidebarCollapsed ? 'justify-center px-0' : 'gap-2.5'
        } ${isDark ? 'border-white/10 bg-[#002140]' : 'border-[#f0f0f0] bg-white'}`}
      >
        <div
          className="flex h-7 w-7 shrink-0 items-center justify-center rounded-[6px] text-white shadow-xs"
          style={{ backgroundColor: 'var(--brand-primary)' }}
        >
          <ShieldHalf className="h-4 w-4" />
        </div>
        {!sidebarCollapsed && (
          <div className="min-w-0 text-left">
            <div
              className={`truncate text-[14.5px] font-bold tracking-tight ${
                isDark ? 'text-white' : 'text-black/88'
              }`}
            >
              企业多租户管理平台
            </div>
          </div>
        )}
      </button>

      <nav aria-label="系统主菜单" className="flex-1 overflow-y-auto py-2.5">
        {menuGroups.map(renderGroup)}
      </nav>
    </aside>
  );
};
