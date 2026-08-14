/** Wspolne ustawienia wykresow - jeden styl osi, siatki i podpowiedzi. */

import type { ReactNode } from 'react';

export const AXIS_STYLE = {
  stroke: '#475569',
  tick: { fill: '#94a3b8', fontSize: 11 },
  tickLine: false,
  axisLine: { stroke: '#334155' },
} as const;

export const GRID_STYLE = {
  stroke: '#1e293b',
  strokeDasharray: '3 3',
  vertical: false,
} as const;

export interface TooltipRow {
  label: string;
  value: string;
  color?: string;
}

export function ChartTooltip({ title, rows }: { title: string; rows: TooltipRow[] }) {
  return (
    <div className="rounded-lg border border-slate-700 bg-slate-900/95 px-3 py-2 text-xs shadow-xl">
      <p className="mb-1 font-medium text-slate-200">{title}</p>
      <ul className="space-y-0.5">
        {rows.map((row) => (
          <li key={row.label} className="flex items-center gap-2">
            {row.color && (
              <span
                className="h-2 w-2 shrink-0 rounded-full"
                style={{ backgroundColor: row.color }}
                aria-hidden
              />
            )}
            <span className="text-slate-400">{row.label}</span>
            <span className="ml-auto font-mono text-slate-100">{row.value}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

export function ChartLegend({ children }: { children: ReactNode }) {
  return (
    <ul className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-slate-400">
      {children}
    </ul>
  );
}

export function LegendItem({ color, label }: { color: string; label: string }) {
  return (
    <li className="flex items-center gap-1.5">
      <span
        className="h-2.5 w-2.5 rounded-sm"
        style={{ backgroundColor: color }}
        aria-hidden
      />
      {label}
    </li>
  );
}
