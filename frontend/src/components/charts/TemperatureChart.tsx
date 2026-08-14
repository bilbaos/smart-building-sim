/**
 * Temperatury: wewnetrzna, zewnetrzna i cieplej wody uzytkowej.
 *
 * Pasmo komfortu jest zaznaczone tlem - kazde wyjscie krzywej poza nie oznacza
 * naruszenie policzone w metrykach komfortu.
 */

import {
  CartesianGrid,
  Line,
  LineChart,
  ReferenceArea,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';

import type { TickSample } from '@/api/types';
import { formatClock, formatDateTime, formatTemp } from '@/lib/format';

import { AXIS_STYLE, ChartLegend, ChartTooltip, GRID_STYLE, LegendItem } from './common';

const INDOOR_COLOR = '#f97316';
const OUTDOOR_COLOR = '#60a5fa';
const DHW_COLOR = '#a78bfa';

interface TemperatureChartProps {
  samples: TickSample[];
  comfortMin: number;
  comfortMax: number;
  height?: number;
}

export function TemperatureChart({
  samples,
  comfortMin,
  comfortMax,
  height = 240,
}: TemperatureChartProps) {
  const data = samples.map((sample) => ({
    timestamp: sample.timestamp,
    label: formatClock(sample.timestamp),
    indoor: sample.indoor_temp_c,
    outdoor: sample.outdoor_temp_c,
    dhw: sample.dhw_temp_c,
  }));

  return (
    <div>
      <ResponsiveContainer width="100%" height={height}>
        <LineChart data={data} margin={{ top: 4, right: 8, bottom: 0, left: -12 }}>
          <CartesianGrid {...GRID_STYLE} />
          <XAxis dataKey="label" minTickGap={48} {...AXIS_STYLE} />
          <YAxis width={48} {...AXIS_STYLE} />
          <ReferenceArea
            y1={comfortMin}
            y2={comfortMax}
            fill="#22c55e"
            fillOpacity={0.07}
            strokeOpacity={0}
          />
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
                    { label: 'Wewnatrz', value: formatTemp(item.indoor), color: INDOOR_COLOR },
                    { label: 'Na zewnatrz', value: formatTemp(item.outdoor), color: OUTDOOR_COLOR },
                    { label: 'CWU', value: formatTemp(item.dhw), color: DHW_COLOR },
                  ]}
                />
              );
            }}
          />
          <Line
            type="monotone"
            dataKey="indoor"
            stroke={INDOOR_COLOR}
            strokeWidth={2}
            dot={false}
            isAnimationActive={false}
          />
          <Line
            type="monotone"
            dataKey="outdoor"
            stroke={OUTDOOR_COLOR}
            strokeWidth={1.5}
            dot={false}
            isAnimationActive={false}
          />
          <Line
            type="monotone"
            dataKey="dhw"
            stroke={DHW_COLOR}
            strokeWidth={1.5}
            strokeDasharray="4 2"
            dot={false}
            isAnimationActive={false}
          />
        </LineChart>
      </ResponsiveContainer>

      <ChartLegend>
        <LegendItem color={INDOOR_COLOR} label="Wewnatrz" />
        <LegendItem color={OUTDOOR_COLOR} label="Na zewnatrz" />
        <LegendItem color={DHW_COLOR} label="Ciepla woda" />
        <LegendItem color="rgba(34, 197, 94, 0.35)" label="Pasmo komfortu" />
      </ChartLegend>
    </div>
  );
}
