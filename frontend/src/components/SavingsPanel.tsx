/**
 * Panel oszczednosci - najwazniejszy wynik pracy.
 *
 * Obok samej kwoty pokazywana jest redukcja ceny srednioważonej, bo tylko ona
 * oddziela efekt przesuniecia obciazen od zmiany ilosci zuzytej energii. Uwagi
 * przygotowane przez backend sa prezentowane bez skrotow: to one informuja, kiedy
 * porownania nie wolno traktowac jako czystego efektu optymalizacji.
 */

import type { ComparisonReport } from '@/api/types';
import {
  formatKw,
  formatKwh,
  formatNumber,
  formatPln,
  formatPrice,
  formatShare,
  formatTemp,
  signed,
} from '@/lib/format';

import { Badge, Card, MetricCard } from './ui';

export function SavingsPanel({ comparison }: { comparison: ComparisonReport }) {
  const { savings } = comparison;
  const gain = savings.cost_saving_pln > 0;

  return (
    <div className="space-y-4">
      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <MetricCard
          label={`Oszczednosc w ${formatNumber(comparison.days, 0)} dni`}
          value={formatPln(savings.cost_saving_pln)}
          hint={`${formatNumber(savings.cost_saving_percent, 1)}% kosztow zakupu`}
          accent={gain ? 'positive' : 'negative'}
        />
        <MetricCard
          label="Redukcja ceny srednioważonej"
          value={formatPrice(savings.price_reduction_pln_per_kwh)}
          hint={`${formatNumber(savings.price_reduction_percent, 1)}% ceny bazowej`}
          accent={savings.price_reduction_pln_per_kwh > 0 ? 'positive' : 'negative'}
        />
        <MetricCard
          label="W skali roku"
          value={formatPln(savings.annual_saving_pln)}
          hint={`miesiecznie ${formatPln(savings.monthly_saving_pln)}`}
          accent={gain ? 'positive' : 'negative'}
        />
        <MetricCard
          label="Udzial tanich stref"
          value={`${savings.low_price_zone_share_delta > 0 ? '+' : ''}${formatShare(
            savings.low_price_zone_share_delta,
          )}`}
          hint={`emisja CO2 ${signed(-savings.co2_saving_kg, 1)} kg`}
          accent={savings.low_price_zone_share_delta > 0 ? 'positive' : 'default'}
        />
      </div>

      <Card
        title="Wiarygodnosc porownania"
        action={
          <Badge
            className={
              comparison.comparable
                ? 'bg-emerald-500/15 text-emerald-300'
                : 'bg-amber-500/15 text-amber-300'
            }
          >
            {comparison.comparable ? 'porownywalne' : 'wymaga komentarza'}
          </Badge>
        }
      >
        <dl className="grid gap-x-6 gap-y-1.5 text-sm sm:grid-cols-2">
          <Row
            label="Roznica zuzycia energii"
            value={`${formatKwh(savings.energy_delta_kwh, 2)} (${formatNumber(
              savings.energy_delta_percent,
              1,
            )}%)`}
          />
          <Row label="Roznica mocy szczytowej" value={formatKw(savings.peak_delta_kw)} />
          <Row label="Oszczednosc czesci zmiennej" value={formatPln(savings.variable_saving_pln)} />
          <Row
            label="Ziarno i okno"
            value={`seed ${comparison.seed}, ${formatNumber(comparison.days, 0)} dni`}
          />
          {comparison.baseline.comfort_min_c != null &&
            comparison.baseline.comfort_max_c != null && (
              <Row
                label="Pasmo komfortu"
                value={`${formatNumber(comparison.baseline.comfort_min_c, 1)} - ${formatTemp(
                  comparison.baseline.comfort_max_c,
                  1,
                )}`}
              />
            )}
        </dl>

        {comparison.notes.length > 0 && (
          <ul className="mt-3 space-y-1.5 border-t border-slate-800 pt-3 text-sm text-amber-200/90">
            {comparison.notes.map((note) => (
              <li key={note} className="flex gap-2">
                <span aria-hidden>-</span>
                <span>{note}</span>
              </li>
            ))}
          </ul>
        )}
      </Card>
    </div>
  );
}

function Row({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex justify-between gap-4">
      <dt className="text-slate-400">{label}</dt>
      <dd className="font-mono text-slate-200">{value}</dd>
    </div>
  );
}
