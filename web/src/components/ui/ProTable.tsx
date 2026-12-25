import React, { useMemo, useState } from 'react';
import {
  ChevronLeft,
  ChevronRight,
  Download,
  RefreshCw,
  SlidersHorizontal,
} from 'lucide-react';
import { useApp } from '../../context/AppContext';
import type { TableDensity } from '../../types/api';

export interface ProColumn<T> {
  key: string;
  title: string;
  width?: string;
  align?: 'left' | 'center' | 'right';
  render: (row: T, index: number) => React.ReactNode;
  csvValue?: (row: T) => string;
}

interface ProTableProps<T> {
  title?: string;
  subtitle?: string;
  columns: ProColumn<T>[];
  data: T[];
  rowKey: (row: T) => string;
  loading?: boolean;
  toolbarLeft?: React.ReactNode;
  toolbarRight?: React.ReactNode;
  onRefresh?: () => void;
  exportFilename?: string;
  selectable?: boolean;
  selectedKeys?: string[];
  onSelectionChange?: (keys: string[]) => void;
  emptyText?: string;
  defaultPageSize?: number;
  maxHeightClass?: string;
  rowClassName?: (row: T) => string;
  ariaLabel?: string;
  serverPagination?: {
    page: number;
    pageSize: number;
    total: number;
    onPageChange: (page: number) => void;
    onPageSizeChange: (pageSize: number) => void;
  };
}

const DENSITY_CELL_PADDING: Record<TableDensity, string> = {
  compact: 'px-3 py-1.5',
  default: 'px-3.5 py-2.5',
  comfortable: 'px-4 py-3.5',
};

export function ProTable<T>({
  title,
  subtitle,
  columns,
  data,
  rowKey,
  loading = false,
  toolbarLeft,
  toolbarRight,
  onRefresh,
  exportFilename,
  selectable = false,
  selectedKeys,
  onSelectionChange,
  emptyText = '暂无符合条件的数据记录',
  defaultPageSize = 10,
  maxHeightClass = 'max-h-[540px]',
  rowClassName,
  ariaLabel = '企业数据表格',
  serverPagination,
}: ProTableProps<T>) {
  const { themeSettings, updateThemeSettings } = useApp();
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(defaultPageSize);
  const [densityOpen, setDensityOpen] = useState(false);
  const [internalSelected, setInternalSelected] = useState<string[]>([]);

  const activeSelected = selectedKeys ?? internalSelected;
  const setSelected = onSelectionChange ?? setInternalSelected;
  const currentPageSize = serverPagination?.pageSize ?? pageSize;
  const totalRecords = serverPagination?.total ?? data.length;
  const totalPages = Math.max(1, Math.ceil(totalRecords / currentPageSize));
  const safePage = Math.min(serverPagination?.page ?? page, totalPages);

  const pagedRows = useMemo(() => {
    if (serverPagination) return data;
    const start = (safePage - 1) * currentPageSize;
    return data.slice(start, start + currentPageSize);
  }, [data, safePage, currentPageSize, serverPagination]);

  const allVisibleKeys = useMemo(() => pagedRows.map((r) => rowKey(r)), [pagedRows, rowKey]);
  const allVisibleChecked =
    allVisibleKeys.length > 0 && allVisibleKeys.every((k) => activeSelected.includes(k));

  const toggleAllVisible = () => {
    if (allVisibleChecked) {
      setSelected(activeSelected.filter((k) => !allVisibleKeys.includes(k)));
    } else {
      setSelected(Array.from(new Set([...activeSelected, ...allVisibleKeys])));
    }
  };

  const toggleRow = (key: string) => {
    if (activeSelected.includes(key)) {
      setSelected(activeSelected.filter((k) => k !== key));
    } else {
      setSelected([...activeSelected, key]);
    }
  };

  const handleExportCsv = () => {
    if (!exportFilename || data.length === 0) return;
    const exportCols = columns.filter((c) => c.csvValue);
    if (exportCols.length === 0) return;
    const header = exportCols.map((c) => `"${c.title.replace(/"/g, '""')}"`).join(',');
    const lines = data.map((row) =>
      exportCols
        .map((c) => `"${String(c.csvValue!(row) ?? '').replace(/"/g, '""')}"`)
        .join(',')
    );
    const csv = '\uFEFF' + [header, ...lines].join('\n');
    const blob = new Blob([csv], { type: 'text/csv;charset=utf-8;' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `${exportFilename}.csv`;
    a.click();
    URL.revokeObjectURL(url);
  };

  const cellPad = DENSITY_CELL_PADDING[themeSettings.density];

  return (
    <div className="ant-card overflow-hidden">
      {/* Toolbar Header */}
      {(title || toolbarLeft || toolbarRight || onRefresh || exportFilename) && (
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[#f0f0f0] px-4 py-3">
          <div className="flex flex-wrap items-center gap-2.5">
            {title && (
              <div className="mr-1">
                <h2 className="text-[14px] font-semibold text-black/88">{title}</h2>
                {subtitle && <p className="text-[12px] text-black/45">{subtitle}</p>}
              </div>
            )}
            {toolbarLeft}
            {selectable && activeSelected.length > 0 && (
              <span className="rounded-[4px] border border-[#91caff] bg-[#e6f4ff] px-2.5 py-0.5 text-[12px] text-[#0958d9]">
                已选 <strong>{activeSelected.length}</strong> 项
                <button
                  type="button"
                  onClick={() => setSelected([])}
                  className="ml-2 underline hover:opacity-80"
                >
                  清空
                </button>
              </span>
            )}
          </div>

          <div className="flex items-center gap-1.5">
            {toolbarRight}
            {exportFilename && (
              <button
                type="button"
                onClick={handleExportCsv}
                disabled={data.length === 0}
                title="导出 CSV"
                className="ant-btn-default inline-flex h-8 items-center gap-1 px-2.5 text-[12px] disabled:opacity-40"
              >
                <Download className="h-3.5 w-3.5" />
                导出
              </button>
            )}
            {onRefresh && (
              <button
                type="button"
                onClick={onRefresh}
                disabled={loading}
                title="刷新数据"
                className="ant-btn-default inline-flex h-8 w-8 items-center justify-center disabled:opacity-50"
              >
                <RefreshCw className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} />
              </button>
            )}
            <div className="relative">
              <button
                type="button"
                onClick={() => setDensityOpen((v) => !v)}
                title="表格密度"
                className="ant-btn-default inline-flex h-8 w-8 items-center justify-center"
              >
                <SlidersHorizontal className="h-3.5 w-3.5" />
              </button>
              {densityOpen && (
                <div
                  onMouseLeave={() => setDensityOpen(false)}
                  className="tian-pop-in absolute right-0 z-30 mt-1 w-28 rounded-[6px] border border-[#f0f0f0] bg-white py-1 shadow-lg"
                >
                  {(
                    [
                      { id: 'compact', label: '紧凑' },
                      { id: 'default', label: '默认' },
                      { id: 'comfortable', label: '宽松' },
                    ] as const
                  ).map((opt) => (
                    <button
                      key={opt.id}
                      type="button"
                      onClick={() => {
                        updateThemeSettings({ density: opt.id });
                        setDensityOpen(false);
                      }}
                      className={`block w-full px-3 py-1.5 text-left text-[12px] hover:bg-[#f5f5f5] ${
                        themeSettings.density === opt.id
                          ? 'brand-soft-bg font-medium'
                          : 'text-black/80'
                      }`}
                    >
                      {opt.label}
                    </button>
                  ))}
                </div>
              )}
            </div>
          </div>
        </div>
      )}

      {/* Semantic Scrollable Table */}
      <div
        tabIndex={0}
        role="region"
        aria-label={ariaLabel}
        className={`table-wrapper ${maxHeightClass}`}
      >
        <table className="ehs-table text-left text-[13px]">
          <thead className="bg-[#fafafa] text-[12.5px] font-semibold text-black/85">
            <tr>
              {selectable && (
                <th className="w-10 border-b border-[#f0f0f0] px-3 py-2.5 text-center">
                  <input
                    type="checkbox"
                    aria-label="全选当前页"
                    checked={allVisibleChecked}
                    onChange={toggleAllVisible}
                    className="h-3.5 w-3.5 rounded border-[#d9d9d9]"
                  />
                </th>
              )}
              {columns.map((col) => (
                <th
                  key={col.key}
                  style={col.width ? { width: col.width } : undefined}
                  className={`border-b border-[#f0f0f0] px-3.5 py-2.5 whitespace-nowrap ${
                    col.align === 'right'
                      ? 'text-right'
                      : col.align === 'center'
                        ? 'text-center'
                        : 'text-left'
                  }`}
                >
                  {col.title}
                </th>
              ))}
            </tr>
          </thead>
          <tbody className="divide-y divide-[#f0f0f0] bg-white">
            {loading && data.length === 0 ? (
              <tr>
                <td
                  colSpan={columns.length + (selectable ? 1 : 0)}
                  className="px-4 py-10 text-center text-[13px] text-black/45"
                >
                  数据加载中…
                </td>
              </tr>
            ) : pagedRows.length === 0 ? (
              <tr>
                <td
                  colSpan={columns.length + (selectable ? 1 : 0)}
                  className="px-4 py-10 text-center text-[13px] text-black/45"
                >
                  {emptyText}
                </td>
              </tr>
            ) : (
              pagedRows.map((row, idx) => {
                const key = rowKey(row);
                const checked = activeSelected.includes(key);
                const extraCls = rowClassName ? rowClassName(row) : '';
                return (
                  <tr
                    key={key}
                    className={`transition-colors hover:bg-[#fafafa] ${
                      checked ? 'bg-[#e6f4ff]/50' : ''
                    } ${extraCls}`}
                  >
                    {selectable && (
                      <td className="px-3 py-2 text-center">
                        <input
                          type="checkbox"
                          aria-label={`选择行 ${key}`}
                          checked={checked}
                          onChange={() => toggleRow(key)}
                          className="h-3.5 w-3.5 rounded border-[#d9d9d9]"
                        />
                      </td>
                    )}
                    {columns.map((col) => (
                      <td
                        key={col.key}
                        className={`${cellPad} ${
                          col.align === 'right'
                            ? 'text-right'
                            : col.align === 'center'
                              ? 'text-center'
                              : 'text-left'
                        }`}
                      >
                        {col.render(row, (safePage - 1) * currentPageSize + idx)}
                      </td>
                    ))}
                  </tr>
                );
              })
            )}
          </tbody>
        </table>
      </div>

      {/* Pagination Footer */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-t border-[#f0f0f0] bg-white px-4 py-2.5 text-[12.5px] text-black/65">
        <div>
          共 <strong className="font-semibold text-black/88">{totalRecords}</strong> 条记录
        </div>
        <div className="flex items-center gap-2">
          <select
            aria-label="每页条数"
            value={currentPageSize}
            onChange={(e) => {
              const nextSize = Number(e.target.value);
              if (serverPagination) {
                serverPagination.onPageSizeChange(nextSize);
                return;
              }
              setPageSize(nextSize);
              setPage(1);
            }}
            className="ant-input h-7 px-2 text-[12px]"
          >
            <option value={10}>10 条/页</option>
            <option value={20}>20 条/页</option>
            <option value={50}>50 条/页</option>
          </select>

          <button
            type="button"
            disabled={safePage <= 1}
            onClick={() => {
              if (serverPagination) {
                serverPagination.onPageChange(Math.max(1, safePage - 1));
                return;
              }
              setPage((p) => Math.max(1, p - 1));
            }}
            aria-label="上一页"
            className="ant-btn-default inline-flex h-7 w-7 items-center justify-center disabled:opacity-40"
          >
            <ChevronLeft className="h-3.5 w-3.5" />
          </button>
          <span className="px-1.5 font-mono text-[12px]">
            <strong className="brand-text">{safePage}</strong> / {totalPages}
          </span>
          <button
            type="button"
            disabled={safePage >= totalPages}
            onClick={() => {
              if (serverPagination) {
                serverPagination.onPageChange(Math.min(totalPages, safePage + 1));
                return;
              }
              setPage((p) => Math.min(totalPages, p + 1));
            }}
            aria-label="下一页"
            className="ant-btn-default inline-flex h-7 w-7 items-center justify-center disabled:opacity-40"
          >
            <ChevronRight className="h-3.5 w-3.5" />
          </button>
        </div>
      </div>
    </div>
  );
}
