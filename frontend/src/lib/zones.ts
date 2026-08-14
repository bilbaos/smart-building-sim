/**
 * Prezentacja stref taryfowych.
 *
 * Kolory sa wspolne dla wykresow, legendy i kafelkow, dzieki czemu strefa nocna
 * wyglada tak samo w kazdym miejscu interfejsu.
 */

import type { DeviceState, Zone } from '@/api/types';

export interface ZoneStyle {
  label: string;
  color: string;
  /** Wypelnienie tla pasma na wykresie cen. */
  fill: string;
  cheap: boolean;
}

export const ZONE_STYLES: Record<Zone, ZoneStyle> = {
  night: { label: 'Nocna', color: '#3b82f6', fill: 'rgba(59, 130, 246, 0.16)', cheap: true },
  day_offpeak: {
    label: 'Dzienna pozaszczytowa',
    color: '#14b8a6',
    fill: 'rgba(20, 184, 166, 0.14)',
    cheap: true,
  },
  day_peak: {
    label: 'Dzienna szczytowa',
    color: '#ef4444',
    fill: 'rgba(239, 68, 68, 0.16)',
    cheap: false,
  },
  cheap: { label: 'Tania', color: '#22c55e', fill: 'rgba(34, 197, 94, 0.16)', cheap: true },
  expensive: {
    label: 'Droga',
    color: '#f97316',
    fill: 'rgba(249, 115, 22, 0.16)',
    cheap: false,
  },
  flat: { label: 'Jednostrefowa', color: '#94a3b8', fill: 'rgba(148, 163, 184, 0.14)', cheap: false },
};

export const zoneStyle = (zone: Zone): ZoneStyle => ZONE_STYLES[zone] ?? ZONE_STYLES.flat;

export interface StateStyle {
  label: string;
  badge: string;
  dot: string;
}

export const DEVICE_STATE_STYLES: Record<DeviceState, StateStyle> = {
  off: { label: 'Wylaczone', badge: 'bg-slate-800 text-slate-400', dot: 'bg-slate-600' },
  idle: { label: 'Czuwanie', badge: 'bg-slate-800 text-slate-300', dot: 'bg-slate-500' },
  pending: { label: 'Zgloszone', badge: 'bg-amber-500/15 text-amber-300', dot: 'bg-amber-400' },
  scheduled: { label: 'Zaplanowane', badge: 'bg-sky-500/15 text-sky-300', dot: 'bg-sky-400' },
  running: { label: 'Pracuje', badge: 'bg-emerald-500/15 text-emerald-300', dot: 'bg-emerald-400' },
  charging: { label: 'Ladowanie', badge: 'bg-emerald-500/15 text-emerald-300', dot: 'bg-emerald-400' },
  discharging: {
    label: 'Rozladowanie',
    badge: 'bg-violet-500/15 text-violet-300',
    dot: 'bg-violet-400',
  },
  heating: { label: 'Grzanie', badge: 'bg-orange-500/15 text-orange-300', dot: 'bg-orange-400' },
  cooling: { label: 'Chlodzenie', badge: 'bg-cyan-500/15 text-cyan-300', dot: 'bg-cyan-400' },
  generating: { label: 'Produkcja', badge: 'bg-yellow-500/15 text-yellow-300', dot: 'bg-yellow-400' },
  done: { label: 'Zakonczone', badge: 'bg-slate-800 text-slate-300', dot: 'bg-slate-500' },
};

export const stateStyle = (state: DeviceState): StateStyle =>
  DEVICE_STATE_STYLES[state] ?? DEVICE_STATE_STYLES.idle;

/** Emoji uzywane jako ikona urzadzenia na rzucie mieszkania. */
export const DEVICE_ICONS: Record<string, string> = {
  'washing-machine': '\u{1F9FA}',
  'tumble-dryer': '\u{1F32C}',
  dishwasher: '\u{1F37D}',
  'robot-vacuum': '\u{1F916}',
  'ev-charger': '\u{1F697}',
  'smart-plug': '\u{1F50C}',
  'heat-pump': '\u{1F525}',
  'water-heater': '\u{1F6BF}',
  'air-conditioner': '\u{2744}',
  blinds: '\u{1FA9F}',
  lightbulb: '\u{1F4A1}',
  'plug-multiple': '\u{1F3E0}',
  'solar-panel': '\u{2600}',
  battery: '\u{1F50B}',
  device: '\u{2699}',
};

export const deviceIcon = (icon: string): string => DEVICE_ICONS[icon] ?? DEVICE_ICONS.device;
