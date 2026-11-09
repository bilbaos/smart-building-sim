/**
 * Przebieg mocy w czasie zestawiony z cena energii.
 *
 * Cena jest rysowana na drugiej osi, dzieki czemu efekt optymalizacji widac
 * bezposrednio: piki poboru powinny lezec w dolinach ceny.
 */

import {
  Area,
  CartesianGrid,
  ComposedChart,
  Line,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';

import type { TickSample } from '@/api/types';
import { formatClock, formatDateTime, formatKw, formatPrice } from '@/lib/format';
import { zoneLabel, type ZoneLabels } from '@/lib/zones';

import { AXIS_STYLE, ChartLegend, ChartTooltip, GRID_STYLE, LegendItem } from './common';

const IMPORT_COLOR = '#38bdf8';
const GENERATION_COLOR = '#facc15';
const PRICE_COLOR = '#f472b6';

export function PowerChart({
  samples,
  zoneLabels,
  height = 260,
}: {
  samples: TickSample[];
  zoneLabels?: ZoneLabels;
  height?: number;
}) {
  const data = samples.map((sample) => ({
    timestamp: sample.timestamp,
    label: formatClock(sample.timestamp),
    grid: sample.grid_import_kw,
    generation: -sample.generation_kw,
    price: sample.price_total,
    zone: sample.zone,
  }));

  return (
    <div>
      <ResponsiveContainer width="100%" height={height}>
        <ComposedChart data={data} margin={{ top: 4, right: 4, bottom: 0, left: -12 }}>
          <CartesianGrid {...GRID_STYLE} />
          <XAxis dataKey="label" minTickGap={48} {...AXIS_STYLE} />
          <YAxis yAxisId="power" width={52} {...AXIS_STYLE} />
          <YAxis yAxisId="price" orientation="right" width={52} {...AXIS_STYLE} />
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
                    { label: 'Pobor z sieci', value: formatKw(item.grid), color: IMPORT_COLOR },
                    {
                      label: 'Produkcja PV',
                      value: formatKw(Math.abs(item.generation)),
                      color: GENERATION_COLOR,
                    },
                    {
                      label: `Cena (${zoneLabel(item.zone, zoneLabels).toLowerCase()})`,
                      value: formatPrice(item.price),
                      color: PRICE_COLOR,
                    },
                  ]}
                />
              );
            }}
          />
          <Area
            yAxisId="power"
            type="monotone"
            dataKey="grid"
            stroke={IMPORT_COLOR}
            fill={IMPORT_COLOR}
            fillOpacity={0.18}
            strokeWidth={1.5}
            isAnimationActive={false}
          />
          <Area
            yAxisId="power"
            type="monotone"
            dataKey="generation"
            stroke={GENERATION_COLOR}
            fill={GENERATION_COLOR}
            fillOpacity={0.15}
            strokeWidth={1.5}
            isAnimationActive={false}
          />
          <Line
            yAxisId="price"
            type="stepAfter"
            dataKey="price"
            stroke={PRICE_COLOR}
            strokeWidth={1.5}
            dot={false}
            isAnimationActive={false}
          />
        </ComposedChart>
      </ResponsiveContainer>

      <ChartLegend>
        <LegendItem color={IMPORT_COLOR} label="Pobor z sieci [kW]" />
        <LegendItem color={GENERATION_COLOR} label="Produkcja PV [kW]" />
        <LegendItem color={PRICE_COLOR} label="Cena [zl/kWh]" />
      </ChartLegend>
    </div>
  );
}
