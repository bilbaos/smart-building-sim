/**
 * Dobowa krzywa cen z podzialem na strefy.
 *
 * Kazdy slupek jest pokolorowany kolorem swojej strefy dystrybucyjnej, dzieki
 * czemu od razu widac, ktore godziny sa tanie - to na nich opiera sie cala logika
 * przesuwania obciazen.
 */

import {
  Bar,
  BarChart,
  Cell,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
  CartesianGrid,
} from 'recharts';

import type { PricePoint } from '@/api/types';
import { formatPrice } from '@/lib/format';
import { zoneLabel, zoneLabelsFromPoints, zoneStyle } from '@/lib/zones';

import { AXIS_STYLE, ChartLegend, ChartTooltip, GRID_STYLE, LegendItem } from './common';

interface PriceChartProps {
  points: PricePoint[];
  /** Godzina podswietlana jako biezaca (0-23). */
  currentHour?: number;
  height?: number;
}

export function PriceChart({ points, currentHour, height = 220 }: PriceChartProps) {
  const data = points.map((point) => ({
    hour: point.hour,
    label: `${String(point.hour).padStart(2, '0')}:00`,
    total: point.total,
    energy: point.energy,
    distribution: point.distribution,
    zone: point.zone,
    zoneLabel: point.zone_label,
  }));

  const usedZones = Array.from(new Set(points.map((point) => point.zone)));
  const labels = zoneLabelsFromPoints(points);

  return (
    <div>
      <ResponsiveContainer width="100%" height={height}>
        <BarChart data={data} margin={{ top: 4, right: 8, bottom: 0, left: -12 }}>
          <CartesianGrid {...GRID_STYLE} />
          <XAxis dataKey="hour" interval={1} {...AXIS_STYLE} />
          <YAxis width={56} {...AXIS_STYLE} />
          <Tooltip
            cursor={{ fill: 'rgba(148, 163, 184, 0.08)' }}
            content={({ active, payload }) => {
              if (!active || !payload?.length) {
                return null;
              }
              const item = payload[0].payload as (typeof data)[number];
              return (
                <ChartTooltip
                  title={`${item.label} - strefa ${item.zoneLabel}`}
                  rows={[
                    { label: 'Razem', value: formatPrice(item.total) },
                    { label: 'Energia', value: formatPrice(item.energy) },
                    { label: 'Dystrybucja', value: formatPrice(item.distribution) },
                  ]}
                />
              );
            }}
          />
          <Bar dataKey="total" radius={[3, 3, 0, 0]} isAnimationActive={false}>
            {data.map((item) => (
              <Cell key={item.hour} fill={zoneStyle(item.zone).color} />
            ))}
          </Bar>
          {currentHour !== undefined && (
            <ReferenceLine
              x={currentHour}
              stroke="#f8fafc"
              strokeDasharray="4 2"
              label={{ value: 'teraz', fill: '#f8fafc', fontSize: 10, position: 'top' }}
            />
          )}
        </BarChart>
      </ResponsiveContainer>

      <ChartLegend>
        {usedZones.map((zone) => (
          <LegendItem key={zone} color={zoneStyle(zone).color} label={zoneLabel(zone, labels)} />
        ))}
      </ChartLegend>
    </div>
  );
}
