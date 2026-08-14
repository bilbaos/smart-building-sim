/**
 * Prezentacja raportu jednego przebiegu.
 *
 * Panele sa celowo rozdzielone (rachunek, energia, komfort, urzadzenia), bo w widoku
 * porownawczym trafiaja do dwoch kolumn obok siebie, a na dashboardzie jeden pod
 * drugim. Kazdy z nich przyjmuje gotowy ``RunReport``, wiec dziala tak samo dla
 * przebiegu wsadowego, na zywo i odczytanego z historii.
 */

import type { RunReport } from '@/api/types';
import {
  formatDuration,
  formatKw,
  formatKwh,
  formatNumber,
  formatPln,
  formatPrice,
  formatShare,
} from '@/lib/format';
import { zoneStyle } from '@/lib/zones';

import { Badge, Card } from './ui';

export function CostPanel({ report }: { report: RunReport }) {
  const rows: Array<[string, string]> = [
    ['Energia', formatPln(report.cost.energy_pln)],
    ['Dystrybucja', formatPln(report.cost.distribution_pln)],
    ['Oplaty stale', formatPln(report.cost.fixed_pln)],
  ];
  if (report.cost.export_revenue_pln > 0) {
    rows.push(['Przychod z oddania', `-${formatPln(report.cost.export_revenue_pln)}`]);
  }

  return (
    <Card title="Rachunek">
      <dl className="space-y-1.5 text-sm">
        {rows.map(([label, value]) => (
          <div key={label} className="flex justify-between gap-4">
            <dt className="text-slate-400">{label}</dt>
            <dd className="font-mono text-slate-200">{value}</dd>
          </div>
        ))}
        <div className="flex justify-between gap-4 border-t border-slate-800 pt-1.5">
          <dt className="font-medium text-slate-200">Razem</dt>
          <dd className="font-mono font-semibold text-slate-50">{formatPln(report.cost.total_pln)}</dd>
        </div>
      </dl>

      <dl className="mt-3 space-y-1.5 border-t border-slate-800 pt-3 text-sm">
        <div className="flex justify-between gap-4">
          <dt className="text-slate-400">Cena srednioważona</dt>
          <dd className="font-mono text-slate-200">
            {formatPrice(report.weighted_average_price_pln_per_kwh)}
          </dd>
        </div>
        <div className="flex justify-between gap-4">
          <dt className="text-slate-400">Prognoza miesieczna</dt>
          <dd className="font-mono text-slate-200">{formatPln(report.projection.monthly_pln)}</dd>
        </div>
        <div className="flex justify-between gap-4">
          <dt className="text-slate-400">Prognoza roczna</dt>
          <dd className="font-mono text-slate-200">{formatPln(report.projection.annual_pln)}</dd>
        </div>
      </dl>
    </Card>
  );
}

export function EnergyPanel({ report }: { report: RunReport }) {
  return (
    <Card title="Energia i moc">
      <dl className="space-y-1.5 text-sm">
        <Row label="Pobor z sieci" value={formatKwh(report.energy.import_kwh)} />
        <Row label="Zuzycie budynku" value={formatKwh(report.energy.consumption_kwh)} />
        {report.energy.generation_kwh > 0 && (
          <>
            <Row label="Produkcja PV" value={formatKwh(report.energy.generation_kwh)} />
            <Row label="Oddane do sieci" value={formatKwh(report.energy.export_kwh)} />
            <Row
              label="Samowystarczalnosc"
              value={formatShare(report.energy.self_sufficiency_ratio)}
            />
          </>
        )}
        <Row label="Moc szczytowa" value={formatKw(report.peak_grid_import_kw)} />
        <Row label="Udzial tanich stref" value={formatShare(report.low_price_zone_share)} />
        <Row label="Emisja CO2" value={`${formatNumber(report.co2_kg, 1)} kg`} />
        {report.curtailed_energy_kwh > 0 && (
          <Row
            label="Ograniczone ladowanie"
            value={formatKwh(report.curtailed_energy_kwh, 2)}
            hint={`${report.load_management_steps} krokow`}
          />
        )}
      </dl>

      {report.zones.length > 0 && (
        <div className="mt-4">
          <p className="field-label">Pobor wedlug strefy</p>
          <div className="flex h-2 overflow-hidden rounded-full bg-slate-800">
            {report.zones.map((zone) => (
              <div
                key={zone.zone}
                style={{ width: `${zone.share * 100}%`, backgroundColor: zoneStyle(zone.zone).color }}
                title={`${zone.label}: ${formatKwh(zone.energy_kwh)}`}
              />
            ))}
          </div>
          <ul className="mt-2 space-y-1 text-xs text-slate-400">
            {report.zones.map((zone) => (
              <li key={zone.zone} className="flex items-center gap-2">
                <span
                  className="h-2 w-2 rounded-sm"
                  style={{ backgroundColor: zoneStyle(zone.zone).color }}
                  aria-hidden
                />
                <span>{zone.label}</span>
                <span className="ml-auto font-mono text-slate-300">
                  {formatKwh(zone.energy_kwh)} ({formatShare(zone.share)})
                </span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </Card>
  );
}

export function ComfortPanel({ report }: { report: RunReport }) {
  const comfort = report.comfort;
  const acceptable = comfort.is_acceptable;

  return (
    <Card
      title="Komfort"
      action={
        <Badge
          className={
            acceptable ? 'bg-emerald-500/15 text-emerald-300' : 'bg-rose-500/15 text-rose-300'
          }
        >
          {acceptable ? 'usluga dostarczona' : 'naruszenia'}
        </Badge>
      }
    >
      <dl className="space-y-1.5 text-sm">
        <Row
          label="Ponizej pasma temperatury"
          value={formatDuration(comfort.indoor_below_band_minutes)}
        />
        <Row
          label="Powyzej pasma temperatury"
          value={formatDuration(comfort.indoor_above_band_minutes)}
        />
        <Row
          label="Najwieksze odchylenie"
          value={`${formatNumber(comfort.max_indoor_deviation_k, 2)} K`}
        />
        <Row
          label="Brak cieplej wody w czasie poboru"
          value={`${formatShare(comfort.dhw_unmet_draw_ratio)} (${formatDuration(
            comfort.dhw_unmet_draw_minutes,
          )})`}
        />
        <Row
          label="Cykle AGD zakonczone"
          value={formatNumber(comfort.completed_appliance_cycles, 0)}
        />
        <Row
          label="Sesje ladowania zakonczone"
          value={formatNumber(comfort.completed_charge_sessions, 0)}
        />
        <Row
          label="Niedotrzymane terminy"
          value={formatNumber(comfort.hard_constraint_violations, 0)}
          alert={comfort.hard_constraint_violations > 0}
        />
        {comfort.unfinished_appliance_cycles > 0 && (
          <Row
            label="Cykle otwarte na koniec okna"
            value={formatNumber(comfort.unfinished_appliance_cycles, 0)}
            hint="efekt brzegowy horyzontu"
          />
        )}
        {comfort.unmet_charge_energy_kwh > 0 && (
          <Row
            label="Niedostarczona energia ladowania"
            value={formatKwh(comfort.unmet_charge_energy_kwh, 2)}
            alert
          />
        )}
      </dl>
    </Card>
  );
}

export function DeviceEnergyPanel({ report }: { report: RunReport }) {
  const devices = report.devices.slice(0, 12);
  const maxShare = devices.reduce((peak, item) => Math.max(peak, item.share), 0) || 1;

  return (
    <Card title="Energia wedlug urzadzen">
      <ul className="space-y-2">
        {devices.map((device) => (
          <li key={device.id}>
            <div className="flex items-baseline justify-between gap-3 text-sm">
              <span className="truncate text-slate-300">{device.name}</span>
              <span className="font-mono text-xs text-slate-400">
                {formatKwh(device.energy_kwh, 2)} ({formatShare(device.share)})
              </span>
            </div>
            <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-slate-800">
              <div
                className="h-full rounded-full bg-sky-500/70"
                style={{ width: `${(device.share / maxShare) * 100}%` }}
              />
            </div>
          </li>
        ))}
      </ul>
    </Card>
  );
}

interface RowProps {
  label: string;
  value: string;
  hint?: string;
  alert?: boolean;
}

function Row({ label, value, hint, alert = false }: RowProps) {
  return (
    <div className="flex justify-between gap-4">
      <dt className="text-slate-400">
        {label}
        {hint && <span className="ml-1 text-xs text-slate-600">({hint})</span>}
      </dt>
      <dd className={`font-mono ${alert ? 'text-rose-300' : 'text-slate-200'}`}>{value}</dd>
    </div>
  );
}
