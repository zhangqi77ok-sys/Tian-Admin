import React from 'react';
import { Check, Moon, Sun, X } from 'lucide-react';
import { useApp } from '../../context/AppContext';
import type { AccentPreset, TableDensity } from '../../types/api';

const ACCENTS: { id: AccentPreset; label: string; color: string }[] = [
  { id: 'blue', label: '拂晓蓝', color: '#1677ff' },
  { id: 'cyan', label: '极客青', color: '#13c2c2' },
  { id: 'green', label: '翡翠绿', color: '#16a34a' },
];

const DENSITIES: { id: TableDensity; label: string; desc: string }[] = [
  { id: 'compact', label: '紧凑', desc: '高信息密度' },
  { id: 'default', label: '默认', desc: 'AntD 标准' },
  { id: 'comfortable', label: '宽松', desc: '舒适阅读' },
];

/**
 * Classic RuoYi-Vue / JeecgBoot Right-Side Theme & Layout Settings Drawer.
 */
export const SettingsDrawer: React.FC = () => {
  const { settingsDrawerOpen, setSettingsDrawerOpen, themeSettings, updateThemeSettings } =
    useApp();

  if (!settingsDrawerOpen) return null;

  return (
    <div className="fixed inset-0 z-50 flex justify-end">
      <div
        className="fixed inset-0 bg-black/35 transition-opacity"
        onClick={() => setSettingsDrawerOpen(false)}
      />
      <aside
        aria-label="系统风格与布局配置"
        className="relative z-10 flex h-full w-80 max-w-[90vw] flex-col bg-white shadow-2xl"
      >
        <div className="flex items-center justify-between border-b border-[#f0f0f0] px-5 py-4">
          <h2 className="text-[15px] font-semibold text-black/88">主题与布局设置</h2>
          <button
            type="button"
            aria-label="关闭设置抽屉"
            onClick={() => setSettingsDrawerOpen(false)}
            className="rounded p-1 text-black/45 hover:bg-[#f5f5f5] hover:text-black/80"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="flex-1 space-y-6 overflow-y-auto p-5 text-[13px]">
          {/* Sidebar Theme */}
          <div>
            <div className="mb-2.5 font-semibold text-black/85">侧边栏主题风格</div>
            <div className="grid grid-cols-2 gap-3">
              <button
                type="button"
                onClick={() => updateThemeSettings({ sidebarTheme: 'dark' })}
                className={`flex flex-col items-center gap-2 rounded-[6px] border p-3 transition-all ${
                  themeSettings.sidebarTheme === 'dark'
                    ? 'brand-soft-bg font-medium'
                    : 'border-[#e5e7eb] hover:border-[#d1d5db]'
                }`}
              >
                <div className="flex h-10 w-16 overflow-hidden rounded border border-black/10">
                  <div className="w-5 bg-[#001529]" />
                  <div className="flex-1 bg-[#f0f2f5]">
                    <div className="h-2.5 bg-white" />
                  </div>
                </div>
                <span className="inline-flex items-center gap-1 text-[12px]">
                  <Moon className="h-3 w-3" /> 深色暗夜
                </span>
              </button>

              <button
                type="button"
                onClick={() => updateThemeSettings({ sidebarTheme: 'light' })}
                className={`flex flex-col items-center gap-2 rounded-[6px] border p-3 transition-all ${
                  themeSettings.sidebarTheme === 'light'
                    ? 'brand-soft-bg font-medium'
                    : 'border-[#e5e7eb] hover:border-[#d1d5db]'
                }`}
              >
                <div className="flex h-10 w-16 overflow-hidden rounded border border-black/10">
                  <div className="w-5 border-r border-black/10 bg-white" />
                  <div className="flex-1 bg-[#f0f2f5]">
                    <div className="h-2.5 bg-white" />
                  </div>
                </div>
                <span className="inline-flex items-center gap-1 text-[12px]">
                  <Sun className="h-3 w-3" /> 浅色明亮
                </span>
              </button>
            </div>
          </div>

          {/* Primary Accent Color */}
          <div>
            <div className="mb-2.5 font-semibold text-black/85">系统主题色</div>
            <div className="grid grid-cols-3 gap-2.5">
              {ACCENTS.map((item) => {
                const active = themeSettings.accent === item.id;
                return (
                  <button
                    key={item.id}
                    type="button"
                    onClick={() => updateThemeSettings({ accent: item.id })}
                    className={`flex flex-col items-center gap-1.5 rounded-[6px] border p-2.5 text-[12px] transition-all ${
                      active
                        ? 'border-[#1677ff] bg-[#f8fafc] font-semibold'
                        : 'border-[#e5e7eb] hover:border-[#d1d5db]'
                    }`}
                  >
                    <span
                      className="flex h-6 w-6 items-center justify-center rounded-full text-white shadow-xs"
                      style={{ backgroundColor: item.color }}
                    >
                      {active && <Check className="h-3.5 w-3.5" />}
                    </span>
                    <span>{item.label}</span>
                  </button>
                );
              })}
            </div>
          </div>

          {/* Table Density */}
          <div>
            <div className="mb-2.5 font-semibold text-black/85">表格默认密度</div>
            <div className="grid grid-cols-3 gap-2">
              {DENSITIES.map((d) => {
                const active = themeSettings.density === d.id;
                return (
                  <button
                    key={d.id}
                    type="button"
                    onClick={() => updateThemeSettings({ density: d.id })}
                    className={`rounded-[6px] border px-2 py-2 text-center transition-all ${
                      active
                        ? 'brand-soft-bg font-semibold'
                        : 'border-[#e5e7eb] text-black/70 hover:border-[#d1d5db]'
                    }`}
                  >
                    <div className="text-[12.5px]">{d.label}</div>
                    <div className="text-[10.5px] opacity-70">{d.desc}</div>
                  </button>
                );
              })}
            </div>
          </div>

          {/* Show TagsView */}
          <div className="flex items-center justify-between border-t border-[#f0f0f0] pt-4">
            <div>
              <div className="font-semibold text-black/85">开启多页签 (TagsView)</div>
              <div className="text-[11.5px] text-black/45">顶部显示已打开页面快捷标签栏</div>
            </div>
            <input
              type="checkbox"
              aria-label="开启多页签"
              checked={themeSettings.showTagsView}
              onChange={(e) => updateThemeSettings({ showTagsView: e.target.checked })}
              className="h-4 w-4 rounded"
            />
          </div>
        </div>
      </aside>
    </div>
  );
};
