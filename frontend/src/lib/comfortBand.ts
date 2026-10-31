/**
 * Pasmo komfortu wybierane w konfiguratorze przed przebiegiem.
 *
 * Granice odpowiadaja walidacji ``ComfortBandOverride`` w backendzie. Gdy uzytkownik
 * zostawi pasmo budynku, zadanie nie niesie nadpisania - przebieg jest wtedy
 * identyczny z przebiegiem bez tej funkcji.
 */

import type { ComfortBandOverride } from '@/api/types';

export const COMFORT_LIMIT_MIN_C = 16;
export const COMFORT_LIMIT_MAX_C = 28;
export const COMFORT_MIN_WIDTH_K = 2;

export interface ComfortBandInput {
  min: string;
  max: string;
}

export interface ComfortBandResult {
  override: ComfortBandOverride;
  error: string | null;
}

/** Wartosci pol w konwencji polskiej (przecinek dziesietny). */
export function bandInput(minC: number, maxC: number): ComfortBandInput {
  return { min: String(minC).replace('.', ','), max: String(maxC).replace('.', ',') };
}

function parseTemperature(raw: string): number | null {
  const text = raw.trim();
  if (text === '') {
    return null;
  }
  const value = Number(text.replace(',', '.'));
  return Number.isFinite(value) ? value : null;
}

/** Sprawdza pasmo i buduje pola zadania; pasmo budynku nie jest wysylane. */
export function resolveComfortBand(
  input: ComfortBandInput,
  building: { comfort_min_c: number; comfort_max_c: number },
): ComfortBandResult {
  const minC = parseTemperature(input.min);
  const maxC = parseTemperature(input.max);
  if (minC === null || maxC === null) {
    return { override: {}, error: 'Podaj obie granice pasma komfortu' };
  }
  if (
    minC < COMFORT_LIMIT_MIN_C ||
    maxC > COMFORT_LIMIT_MAX_C ||
    minC > COMFORT_LIMIT_MAX_C ||
    maxC < COMFORT_LIMIT_MIN_C
  ) {
    return {
      override: {},
      error: `Temperatury musza miescic sie w zakresie ${COMFORT_LIMIT_MIN_C}-${COMFORT_LIMIT_MAX_C} C`,
    };
  }
  if (maxC - minC < COMFORT_MIN_WIDTH_K) {
    return {
      override: {},
      error: `Gorna granica musi byc co najmniej ${COMFORT_MIN_WIDTH_K} K wyzsza od dolnej`,
    };
  }
  if (minC === building.comfort_min_c && maxC === building.comfort_max_c) {
    return { override: {}, error: null };
  }
  return { override: { comfort_min_c: minC, comfort_max_c: maxC }, error: null };
}
