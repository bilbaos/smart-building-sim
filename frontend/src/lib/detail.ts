/**
 * Odczyt slownika ``detail`` z migawki urzadzenia.
 *
 * Backend wysyla tam wartosci specyficzne dla typu urzadzenia (faza cyklu, stan
 * naladowania, nastawa), wiec po stronie interfejsu jest to slownik nieznanego
 * kształtu. Zamiast opisywac kazdy typ osobno, kafelek wybiera z niego znane klucze
 * i formatuje je wedlug jednej tabeli - dodanie pola w modelu urzadzenia nie wymaga
 * wtedy zmian w komponentach.
 */

import type { DeviceSnapshot } from '@/api/types';
import {
  formatDuration,
  formatKw,
  formatKwh,
  formatNumber,
  formatShare,
  formatTemp,
} from '@/lib/format';

export const detailNumber = (detail: Record<string, unknown>, key: string): number | null => {
  const value = detail[key];
  return typeof value === 'number' && Number.isFinite(value) ? value : null;
};

export const detailBoolean = (detail: Record<string, unknown>, key: string): boolean | null => {
  const value = detail[key];
  return typeof value === 'boolean' ? value : null;
};

export const detailText = (detail: Record<string, unknown>, key: string): string | null => {
  const value = detail[key];
  return typeof value === 'string' && value.length > 0 ? value : null;
};

export interface DetailChip {
  key: string;
  label: string;
  value: string;
}

interface ChipSpec {
  label: string;
  format: (value: number) => string;
  /** Pomija pole, gdy wartosc nie wnosi informacji (np. zerowy licznik). */
  skipWhenZero?: boolean;
}

/** Kolejnosc wpisow wyznacza kolejnosc pokazywania - najwazniejsze pola sa pierwsze. */
const NUMERIC_CHIPS: Array<[string, ChipSpec]> = [
  ['soc_ratio', { label: 'Naladowanie', format: formatShare }],
  ['target_soc_kwh', { label: 'Cel na godzine', format: (value) => formatKwh(value, 1) }],
  ['remaining_kwh', { label: 'Do naladowania', format: (value) => formatKwh(value, 2) }],
  ['remaining_minutes', { label: 'Pozostalo', format: formatDuration }],
  ['temperature_c', { label: 'Wyplyw', format: formatTemp }],
  ['setpoint_c', { label: 'Nastawa', format: formatTemp }],
  ['cop', { label: 'COP', format: (value) => formatNumber(value, 2) }],
  ['thermal_kw', { label: 'Moc cieplna', format: formatKw }],
  ['cooling_kw', { label: 'Moc chlodnicza', format: formatKw }],
  ['stored_kwh', { label: 'Zgromadzone', format: (value) => formatKwh(value, 2) }],
  ['open_percent', { label: 'Otwarcie', format: (value) => `${formatNumber(value, 0)}%` }],
  ['solar_gain_kw', { label: 'Zysk sloneczny', format: formatKw }],
  ['poa_w_m2', { label: 'Naslonecznienie', format: (value) => `${formatNumber(value, 0)} W/m2` }],
  ['produced_kwh', { label: 'Wyprodukowano', format: (value) => formatKwh(value, 1) }],
  ['cycle_energy_kwh', { label: 'Energia cyklu', format: (value) => formatKwh(value, 2) }],
  [
    'queued_requests',
    { label: 'W kolejce', format: (value) => formatNumber(value, 0), skipWhenZero: true },
  ],
  ['forced_minutes', { label: 'Ladowanie awaryjne', format: formatDuration, skipWhenZero: true }],
  [
    'curtailed_kwh',
    { label: 'Ograniczono', format: (value) => formatKwh(value, 2), skipWhenZero: true },
  ],
  [
    'deadline_misses',
    { label: 'Terminy niedotrzymane', format: (value) => formatNumber(value, 0), skipWhenZero: true },
  ],
];

const MAX_CHIPS = 4;

export function detailChips(snapshot: DeviceSnapshot, limit = MAX_CHIPS): DetailChip[] {
  const chips: DetailChip[] = [];

  const phase = detailText(snapshot.detail, 'phase');
  if (phase) {
    chips.push({ key: 'phase', label: 'Faza', value: phase });
  }
  const mode = detailText(snapshot.detail, 'mode');
  if (mode) {
    chips.push({ key: 'mode', label: 'Tryb', value: BATTERY_MODE_LABELS[mode] ?? mode });
  }

  for (const [key, spec] of NUMERIC_CHIPS) {
    if (chips.length >= limit) {
      break;
    }
    const value = detailNumber(snapshot.detail, key);
    if (value === null || (spec.skipWhenZero && value === 0)) {
      continue;
    }
    chips.push({ key, label: spec.label, value: spec.format(value) });
  }

  return chips.slice(0, limit);
}

const BATTERY_MODE_LABELS: Record<string, string> = {
  idle: 'Bezczynny',
  self_consumption: 'Autokonsumpcja',
  price_arbitrage: 'Plan wg cen i PV',
};
