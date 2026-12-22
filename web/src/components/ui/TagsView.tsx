import React, { useState } from 'react';
import { ChevronDown, RefreshCw, X, XCircle } from 'lucide-react';
import { ALL_ROUTES } from '../../config/menu';
import { useApp } from '../../context/AppContext';

/**
 * Iconic RuoYi-Vue / JeecgBoot 36px Multi-Tab TagsView Strip.
 */
export const TagsView: React.FC = () => {
  const {
    activeRoute,
    openTabs,
    navigate,
    closeTab,
    closeOtherTabs,
    closeAllTabs,
    refreshActiveTab,
    themeSettings,
  } = useApp();
  const [menuOpen, setMenuOpen] = useState(false);

  if (!themeSettings.showTagsView) return null;

  return (
    <div className="flex h-9 items-center justify-between border-b border-[#e8e8e8] bg-white px-3 shadow-[0_1px_2px_rgba(0,0,0,0.02)]">
      {/* Scrollable Tab Items */}
      <div className="flex min-w-0 flex-1 items-center gap-1.5 overflow-x-auto py-1 pr-2">
        {openTabs.map((routeId) => {
          const meta = ALL_ROUTES[routeId];
          if (!meta) return null;
          const isActive = activeRoute === routeId;
          const canClose = !meta.pinned;
          return (
            <div
              key={routeId}
              className={`group inline-flex h-[26px] shrink-0 items-center gap-1.5 rounded-[4px] border px-2.5 text-[12px] transition-all ${
                isActive
                  ? 'brand-soft-bg font-medium'
                  : 'border-[#e5e7eb] bg-white text-black/65 hover:border-[#d1d5db] hover:text-black/88'
              }`}
            >
              <button
                type="button"
                onClick={() => navigate(routeId)}
                className="inline-flex items-center gap-1.5 whitespace-nowrap"
              >
                {isActive && (
                  <span
                    className="h-1.5 w-1.5 rounded-full"
                    style={{ backgroundColor: 'var(--brand-primary)' }}
                  />
                )}
                <span>{meta.label}</span>
              </button>
              {canClose && (
                <button
                  type="button"
                  aria-label={`关闭 ${meta.label} 标签`}
                  onClick={(e) => {
                    e.stopPropagation();
                    closeTab(routeId);
                  }}
                  className="rounded-full p-0.5 text-black/40 transition-colors hover:bg-black/10 hover:text-black/80"
                >
                  <X className="h-2.5 w-2.5" />
                </button>
              )}
            </div>
          );
        })}
      </div>

      {/* Right Tags Action Dropdown */}
      <div className="relative shrink-0 border-l border-[#f0f0f0] pl-2">
        <button
          type="button"
          onClick={() => setMenuOpen((v) => !v)}
          className="inline-flex h-6 items-center gap-1 rounded-[4px] px-2 text-[12px] text-black/65 hover:bg-[#f5f5f5] hover:text-black/88"
        >
          <span>页签操作</span>
          <ChevronDown className="h-3 w-3" />
        </button>

        {menuOpen && (
          <div
            onMouseLeave={() => setMenuOpen(false)}
            className="tian-pop-in absolute right-0 z-30 mt-1 w-32 rounded-[6px] border border-[#f0f0f0] bg-white py-1 text-[12px] shadow-lg"
          >
            <button
              type="button"
              onClick={() => {
                refreshActiveTab();
                setMenuOpen(false);
              }}
              className="flex w-full items-center gap-2 px-3 py-1.5 text-left text-black/80 hover:bg-[#f5f5f5]"
            >
              <RefreshCw className="h-3 w-3" />
              刷新当前
            </button>
            <button
              type="button"
              onClick={() => {
                closeOtherTabs();
                setMenuOpen(false);
              }}
              className="flex w-full items-center gap-2 px-3 py-1.5 text-left text-black/80 hover:bg-[#f5f5f5]"
            >
              <X className="h-3 w-3" />
              关闭其他
            </button>
            <button
              type="button"
              onClick={() => {
                closeAllTabs();
                setMenuOpen(false);
              }}
              className="flex w-full items-center gap-2 px-3 py-1.5 text-left text-[#cf1322] hover:bg-[#fff2f0]"
            >
              <XCircle className="h-3 w-3" />
              关闭全部
            </button>
          </div>
        )}
      </div>
    </div>
  );
};
