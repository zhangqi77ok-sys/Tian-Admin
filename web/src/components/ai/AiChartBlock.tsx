import React, { useMemo, useState } from 'react';
import { BarChart3, LineChart, Table2 } from 'lucide-react';

export interface ChartSeries {
  name: string;
  data: number[];
}

export interface ChartSpec {
  type?: 'line' | 'bar' | 'area';
  title?: string;
  xAxis: string[];
  series: ChartSeries[];
}

const PALETTE = ['#1677ff', '#10b981', '#f59e0b', '#8b5cf6', '#ef4444', '#06b6d4'];

export function parseChartSpec(raw: string): ChartSpec | null {
  try {
    const obj = JSON.parse(raw) as Record<string, unknown>;
    if (!obj || typeof obj !== 'object') return null;
    if (!Array.isArray(obj.xAxis) || !Array.isArray(obj.series) || obj.series.length === 0) {
      return null;
    }
    const xAxis = obj.xAxis.map((x) => String(x));
    const series: ChartSeries[] = [];
    for (const s of obj.series) {
      if (!s || typeof s !== 'object') continue;
      const sr = s as Record<string, unknown>;
      if (!Array.isArray(sr.data)) continue;
      series.push({
        name: String(sr.name || '数值'),
        data: sr.data.map((v) => {
          const n = Number(v);
          return Number.isFinite(n) ? n : 0;
        }),
      });
    }
    if (series.length === 0 || xAxis.length === 0) return null;
    const rawType = String(obj.type || 'line').toLowerCase();
    const chartType: 'line' | 'bar' | 'area' =
      rawType === 'bar' ? 'bar' : rawType === 'area' ? 'area' : 'line';
    return {
      type: chartType,
      title: obj.title ? String(obj.title) : undefined,
      xAxis,
      series,
    };
  } catch {
    return null;
  }
}

export const AiChartBlock: React.FC<{ spec: ChartSpec }> = ({ spec }) => {
  const [viewMode, setViewMode] = useState<'line' | 'bar' | 'table'>(
    spec.type === 'bar' ? 'bar' : 'line'
  );
  const [hoverIdx, setHoverIdx] = useState<number | null>(null);

  const W = 640;
  const H = 230;
  const PAD = { top: 22, right: 20, bottom: 34, left: 48 };
  const innerW = W - PAD.left - PAD.right;
  const innerH = H - PAD.top - PAD.bottom;

  const { maxVal, minVal, ticks } = useMemo(() => {
    let min = 0;
    let max = 0;
    for (const s of spec.series) {
      for (const v of s.data) {
        if (v > max) max = v;
        if (v < min) min = v;
      }
    }
    if (max === min) max = min + 10;
    const niceMax = max * 1.12;
    const tickCount = 4;
    const t: number[] = [];
    for (let i = 0; i <= tickCount; i += 1) {
      t.push(min + ((niceMax - min) * i) / tickCount);
    }
    return { maxVal: niceMax, minVal: min, ticks: t };
  }, [spec.series]);

  const xPos = (idx: number) => {
    if (spec.xAxis.length <= 1) return PAD.left + innerW / 2;
    return PAD.left + (innerW * idx) / (spec.xAxis.length - 1);
  };

  const yPos = (val: number) => {
    const ratio = (val - minVal) / (maxVal - minVal || 1);
    return PAD.top + innerH - ratio * innerH;
  };

  const formatTick = (v: number) => {
    if (Math.abs(v) >= 1000) return `${(v / 1000).toFixed(1)}k`;
    return Number.isInteger(v) ? String(v) : v.toFixed(1);
  };

  const stepLabel = Math.max(1, Math.ceil(spec.xAxis.length / 8));

  return (
    <div className="my-2.5 overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm">
      {/* 头部标题 + 切换按钮 */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 bg-slate-50/70 px-3.5 py-2">
        <div className="flex items-center gap-2">
          <span className="h-2 w-2 rounded-full bg-[#1677ff]" />
          <span className="text-[12.5px] font-semibold text-slate-900">
            {spec.title || '数据分析趋势图'}
          </span>
        </div>
        <div className="inline-flex rounded-md border border-slate-200 bg-white p-0.5 text-[11px]">
          <button
            type="button"
            onClick={() => setViewMode('line')}
            className={`inline-flex items-center gap-1 rounded px-2 py-0.5 transition ${
              viewMode === 'line' ? 'bg-blue-50 font-medium text-[#1677ff]' : 'text-slate-500 hover:text-slate-800'
            }`}
          >
            <LineChart className="h-3 w-3" />
            趋势
          </button>
          <button
            type="button"
            onClick={() => setViewMode('bar')}
            className={`inline-flex items-center gap-1 rounded px-2 py-0.5 transition ${
              viewMode === 'bar' ? 'bg-blue-50 font-medium text-[#1677ff]' : 'text-slate-500 hover:text-slate-800'
            }`}
          >
            <BarChart3 className="h-3 w-3" />
            柱状
          </button>
          <button
            type="button"
            onClick={() => setViewMode('table')}
            className={`inline-flex items-center gap-1 rounded px-2 py-0.5 transition ${
              viewMode === 'table' ? 'bg-blue-50 font-medium text-[#1677ff]' : 'text-slate-500 hover:text-slate-800'
            }`}
          >
            <Table2 className="h-3 w-3" />
            表格
          </button>
        </div>
      </div>

      {/* 图例 */}
      {viewMode !== 'table' && (
        <div className="flex flex-wrap items-center gap-3 px-4 pt-2.5 text-[11px] text-slate-600">
          {spec.series.map((s, si) => (
            <span key={si} className="inline-flex items-center gap-1.5">
              <span
                className="h-2.5 w-2.5 rounded-sm"
                style={{ backgroundColor: PALETTE[si % PALETTE.length] }}
              />
              {s.name}
            </span>
          ))}
        </div>
      )}

      {/* 图表主体 */}
      {viewMode === 'table' ? (
        <div className="max-h-[260px] overflow-auto">
          <table className="w-full border-collapse text-left text-[12px]">
            <thead>
              <tr className="border-b border-slate-200 bg-slate-50">
                <th className="px-3 py-1.5 font-semibold text-slate-700">维度</th>
                {spec.series.map((s, si) => (
                  <th key={si} className="px-3 py-1.5 text-right font-semibold text-slate-700">
                    {s.name}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {spec.xAxis.map((label, xi) => (
                <tr key={xi} className={xi % 2 === 1 ? 'bg-slate-50/40' : 'bg-white'}>
                  <td className="px-3 py-1.5 text-slate-700">{label}</td>
                  {spec.series.map((s, si) => (
                    <td key={si} className="px-3 py-1.5 text-right font-mono text-slate-800">
                      {s.data[xi] ?? 0}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <div className="relative px-2 pb-2">
          <svg
            viewBox={`0 0 ${W} ${H}`}
            className="h-[220px] w-full select-none"
            onMouseLeave={() => setHoverIdx(null)}
          >
            {/* 水平网格线 + Y 轴刻度 */}
            {ticks.map((tv, ti) => {
              const y = yPos(tv);
              return (
                <g key={ti}>
                  <line
                    x1={PAD.left}
                    y1={y}
                    x2={W - PAD.right}
                    y2={y}
                    stroke="#e2e8f0"
                    strokeDasharray={ti === 0 ? undefined : '4 4'}
                  />
                  <text
                    x={PAD.left - 8}
                    y={y + 4}
                    textAnchor="end"
                    fontSize="10"
                    fill="#64748b"
                  >
                    {formatTick(tv)}
                  </text>
                </g>
              );
            })}

            {/* X 轴标签 */}
            {spec.xAxis.map((label, xi) => {
              if (xi % stepLabel !== 0 && xi !== spec.xAxis.length - 1) return null;
              const x =
                viewMode === 'bar'
                  ? PAD.left + ((xi + 0.5) * innerW) / spec.xAxis.length
                  : xPos(xi);
              return (
                <text key={xi} x={x} y={H - 10} textAnchor="middle" fontSize="10" fill="#64748b">
                  {label.length > 10 ? `${label.slice(0, 10)}…` : label}
                </text>
              );
            })}

            {/* 折线 / 面积图 */}
            {viewMode === 'line' &&
              spec.series.map((s, si) => {
                const color = PALETTE[si % PALETTE.length];
                const pts = spec.xAxis.map((_, xi) => `${xPos(xi)},${yPos(s.data[xi] ?? 0)}`);
                const linePath = `M ${pts.join(' L ')}`;
                const areaPath = `${linePath} L ${xPos(spec.xAxis.length - 1)},${yPos(minVal)} L ${xPos(0)},${yPos(minVal)} Z`;
                return (
                  <g key={si}>
                    <path d={areaPath} fill={color} opacity="0.1" />
                    <path d={linePath} fill="none" stroke={color} strokeWidth="2.2" strokeLinejoin="round" />
                    {spec.xAxis.map((_, xi) => {
                      const cx = xPos(xi);
                      const cy = yPos(s.data[xi] ?? 0);
                      const active = hoverIdx === xi;
                      return (
                        <circle
                          key={xi}
                          cx={cx}
                          cy={cy}
                          r={active ? 4.8 : 2.8}
                          fill={active ? '#fff' : color}
                          stroke={color}
                          strokeWidth={active ? 2.2 : 1}
                        />
                      );
                    })}
                  </g>
                );
              })}

            {/* 柱状图 */}
            {viewMode === 'bar' &&
              spec.xAxis.map((_, xi) => {
                const groupW = innerW / spec.xAxis.length;
                const barCount = spec.series.length;
                const innerGap = 3;
                const barW = Math.max(4, Math.min(28, (groupW * 0.72 - innerGap * (barCount - 1)) / barCount));
                const groupStart =
                  PAD.left + xi * groupW + (groupW - (barW * barCount + innerGap * (barCount - 1))) / 2;
                return (
                  <g key={xi}>
                    {spec.series.map((s, si) => {
                      const val = s.data[xi] ?? 0;
                      const x = groupStart + si * (barW + innerGap);
                      const y = yPos(val);
                      const h = Math.max(1, yPos(minVal) - y);
                      return (
                        <rect
                          key={si}
                          x={x}
                          y={y}
                          width={barW}
                          height={h}
                          rx={3}
                          fill={PALETTE[si % PALETTE.length]}
                          opacity={hoverIdx === null || hoverIdx === xi ? 0.92 : 0.45}
                        />
                      );
                    })}
                  </g>
                );
              })}

            {/* 悬停交互热区 */}
            {spec.xAxis.map((_, xi) => {
              const colW = innerW / spec.xAxis.length;
              const x =
                viewMode === 'bar'
                  ? PAD.left + xi * colW
                  : xPos(xi) - colW / 2;
              return (
                <rect
                  key={xi}
                  x={Math.max(PAD.left, x)}
                  y={PAD.top}
                  width={colW}
                  height={innerH}
                  fill="transparent"
                  onMouseEnter={() => setHoverIdx(xi)}
                />
              );
            })}
          </svg>

          {/* 悬停 Tooltip */}
          {hoverIdx !== null && spec.xAxis[hoverIdx] !== undefined && (
            <div className="pointer-events-none absolute right-4 top-2 rounded-lg border border-slate-200 bg-white/95 px-2.5 py-1.5 text-[11px] shadow-md backdrop-blur">
              <div className="mb-1 font-semibold text-slate-800">{spec.xAxis[hoverIdx]}</div>
              {spec.series.map((s, si) => (
                <div key={si} className="flex items-center justify-between gap-3">
                  <span className="inline-flex items-center gap-1 text-slate-600">
                    <span
                      className="h-2 w-2 rounded-full"
                      style={{ backgroundColor: PALETTE[si % PALETTE.length] }}
                    />
                    {s.name}
                  </span>
                  <span className="font-mono font-semibold text-slate-900">
                    {s.data[hoverIdx] ?? 0}
                  </span>
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
};
