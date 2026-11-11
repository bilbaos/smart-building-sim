/**
 * Edycja cennika taryfy w panelu administratora.
 *
 * Formularz zmienia tylko liczby: stawki energii i dystrybucji kazdego cennika,
 * oplaty stale, cene odsprzedazy i date obowiazywania. Strefy i harmonogram zostaja
 * bez zmian, wiec nowa wersja zawsze przejdzie walidacje struktury po stronie
 * serwera. Zapis tworzy nowa wersje cennika - starsze przebiegi zachowuja ceny,
 * z ktorymi je policzono.
 */

import type { FixedFees, TariffDefinition, Zone } from '@/api/types';
import { zoneLabel } from '@/lib/zones';

export type FixedFeeKey = keyof FixedFees;

export const FIXED_FEE_LABELS: Record<FixedFeeKey, string> = {
  network_fixed_monthly: 'Oplata sieciowa stala',
  subscription_monthly: 'Oplata abonamentowa',
  trade_monthly: 'Oplata handlowa',
};

export interface RateDraft {
  energy: string;
  distribution: string;
}

export interface PriceDraft {
  validFrom: string;
  feedIn: string;
  fixedFees: Record<FixedFeeKey, string>;
  /** Cennik -> strefa -> stawki jako tekst z formularza. */
  rates: Record<string, Partial<Record<Zone, RateDraft>>>;
}

export interface PriceDraftResult {
  definition: TariffDefinition | null;
  /** Bledy wedlug klucza pola, np. ``standard.night.energy`` albo ``feedIn``. */
  errors: Record<string, string>;
}

const DATE_PATTERN = /^\d{4}-\d{2}-\d{2}$/;

function text(value: number): string {
  return String(value);
}

export function rateKey(priceSet: string, zone: Zone, part: keyof RateDraft): string {
  return `${priceSet}.${zone}.${part}`;
}

export function draftFromDefinition(definition: TariffDefinition): PriceDraft {
  const rates: PriceDraft['rates'] = {};
  for (const [setId, priceSet] of Object.entries(definition.price_sets)) {
    const zones: Partial<Record<Zone, RateDraft>> = {};
    for (const [zone, rate] of Object.entries(priceSet.rates) as Array<
      [Zone, { energy: number; distribution: number }]
    >) {
      zones[zone] = { energy: text(rate.energy), distribution: text(rate.distribution) };
    }
    rates[setId] = zones;
  }
  return {
    validFrom: definition.valid_from ?? '',
    feedIn: text(definition.feed_in_price_pln_per_kwh),
    fixedFees: {
      network_fixed_monthly: text(definition.fixed_fees.network_fixed_monthly),
      subscription_monthly: text(definition.fixed_fees.subscription_monthly),
      trade_monthly: text(definition.fixed_fees.trade_monthly),
    },
    rates,
  };
}

/** Liczba nieujemna; akceptuje przecinek dziesietny. */
export function parsePrice(raw: string): number | null {
  const trimmed = raw.trim().replace(',', '.');
  if (trimmed === '') {
    return null;
  }
  const value = Number(trimmed);
  return Number.isFinite(value) && value >= 0 ? value : null;
}

/** Sklada nowa definicje z formularza; struktura taryfy pochodzi z ``base``. */
export function applyDraft(base: TariffDefinition, draft: PriceDraft): PriceDraftResult {
  const errors: Record<string, string> = {};
  const read = (key: string, raw: string): number => {
    const value = parsePrice(raw);
    if (value === null) {
      errors[key] = 'Podaj liczbe nieujemna';
      return 0;
    }
    return value;
  };

  const validFrom = draft.validFrom.trim();
  if (validFrom && !DATE_PATTERN.test(validFrom)) {
    errors.validFrom = 'Data w formacie RRRR-MM-DD';
  }

  const fixedFees = {} as FixedFees;
  for (const key of Object.keys(FIXED_FEE_LABELS) as FixedFeeKey[]) {
    fixedFees[key] = read(`fixed.${key}`, draft.fixedFees[key]);
  }

  const priceSets: TariffDefinition['price_sets'] = {};
  for (const [setId, priceSet] of Object.entries(base.price_sets)) {
    const rates: TariffDefinition['price_sets'][string]['rates'] = {};
    for (const zone of Object.keys(priceSet.rates) as Zone[]) {
      const rate = draft.rates[setId]?.[zone] ?? { energy: '', distribution: '' };
      rates[zone] = {
        energy: read(rateKey(setId, zone, 'energy'), rate.energy),
        distribution: read(rateKey(setId, zone, 'distribution'), rate.distribution),
      };
    }
    priceSets[setId] = { ...priceSet, rates };
  }

  const feedIn = read('feedIn', draft.feedIn);
  if (Object.keys(errors).length > 0) {
    return { definition: null, errors };
  }
  return {
    definition: {
      ...base,
      valid_from: validFrom || null,
      feed_in_price_pln_per_kwh: feedIn,
      fixed_fees: fixedFees,
      price_sets: priceSets,
    },
    errors,
  };
}

/** Czytelna lista roznic - administrator widzi ja przed opublikowaniem wersji. */
export function describeChanges(before: TariffDefinition, after: TariffDefinition): string[] {
  const changes: string[] = [];
  type Value = number | string | null;
  const compare = (label: string, previous: Value, next: Value) => {
    if (previous !== next) {
      changes.push(`${label}: ${previous ?? '-'} -> ${next ?? '-'}`);
    }
  };

  compare('Obowiazuje od', before.valid_from, after.valid_from);
  compare('Cena odsprzedazy', before.feed_in_price_pln_per_kwh, after.feed_in_price_pln_per_kwh);
  for (const key of Object.keys(FIXED_FEE_LABELS) as FixedFeeKey[]) {
    compare(FIXED_FEE_LABELS[key], before.fixed_fees[key], after.fixed_fees[key]);
  }
  for (const [setId, priceSet] of Object.entries(after.price_sets)) {
    const previous = before.price_sets[setId];
    for (const [zone, rate] of Object.entries(priceSet.rates) as Array<
      [Zone, { energy: number; distribution: number }]
    >) {
      const old = previous?.rates[zone];
      const prefix = `${priceSet.label} / ${zoneLabel(zone, after.zones)}`;
      compare(`${prefix} - energia`, old?.energy ?? null, rate.energy);
      compare(`${prefix} - dystrybucja`, old?.distribution ?? null, rate.distribution);
    }
  }
  return changes;
}
