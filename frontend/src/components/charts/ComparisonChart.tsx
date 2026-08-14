/**
 * Zestawienie dwoch przebiegow na jednym wykresie.
 *
 * Oba szeregi maja te sama siatke czasu (wspolne dane wejsciowe i ten sam krok
 * zapisu), wiec probki lacza sie po indeksie. Rozjechanie sie dlugosci szeregow
 * oznaczaloby, ze przebiegi nie sa porownywalne - wykres przycina sie wtedy do
 * krotszego z nich, zamiast rysowac wprowadzajacy w blad ogon.
 */

import {
  CartesianGrid,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';

import type { TickSample } from '@/api/types';
import { formatDateTime, formatDay } from '@/lib/format';

import { AXIS_STYLE, ChartLegend, ChartTooltip, GRID_STYLE, LegendItem } from './common';

const BASELINE_COLOR = '#f87171';
const OPTIMIZED_COLOR = '#34d399';

export type ComparisonMetric = 'cost' | 'power' | 'indoor';

interface ComparisonChartProps {
  baseline: TickSample[];
  optimized: TickSample[];
  metric: ComparisonMetric;
  format: (value: number) => string;
  height?: number;
}

const PICKERS: Record<ComparisonMetric, (sample: TickSample) => number> = {
  cost: (sample) => sample.cumulative_cost_pln,
  power: (sample) => sample.grid_import_kw,
  indoor: (sample) => sample.indoor_temp_c,
};

export function ComparisonChart({
  baseline,
  optimized,
  metric,
  format,
  height = 260,
}: ComparisonChartProps) {
  const pick = PICKERS[metric];
  const length = Math.min(baseline.length, optimized.length);

  const data = Array.from({ length }, (_, index) => ({
    timestamp: baseline[index].timestamp,
    label: formatDay(baseline[index].timestamp),
    baseline: pick(baseline[index]),
    optimized: pick(optimized[index]),
  }));

  return (
    <div>
      <ResponsiveContainer width="100%" height={height}>
        <LineChart data={data} margin={{ top: 4, right: 8, bottom: 0, left: -12 }}>
          <CartesianGrid {...GRID_STYLE} />
          <XAxis dataKey="label" minTickGap={64} {...AXIS_STYLE} />
          <YAxis width={56} {...AXIS_STYLE} />
          <Tooltip
            content={({ active, payload }) => {
              if (!active || !payload?.length) {
                return null;
              }
              const item = payload[0].payload as (typeof data)[number];
              return (
                <ChartTooltip
                  title={formatDateTime(item.timestamp)}
                  rows={[
                    {
                      label: 'Bez optymalizacji',
                      value: format(item.baseline),
                      color: BASELINE_COLOR,
                    },
                    {
                      label: 'Z optymalizacja',
                      value: format(item.optimized),
                      color: OPTIMIZED_COLOR,
                    },
                    {
                      label: 'Roznica',
                      value: format(item.optimized - item.baseline),
                    },
                  ]}
                />
              );
            }}
          />
          <Line
            type="monotone"
            dataKey="baseline"
            stroke={BASELINE_COLOR}
            strokeWidth={1.8}
            dot={false}
            isAnimationActive={false}
          />
          <Line
            type="monotone"
            dataKey="optimized"
            stroke={OPTIMIZED_COLOR}
            strokeWidth={1.8}
            dot={false}
            isAnimationActive={false}
          />
        </LineChart>
      </ResponsiveContainer>

      <ChartLegend>
        <LegendItem color={BASELINE_COLOR} label="Bez optymalizacji" />
        <LegendItem color={OPTIMIZED_COLOR} label="Z optymalizacja" />
      </ChartLegend>
    </div>
  );
}
