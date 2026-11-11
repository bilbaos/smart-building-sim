/**
 * Testy edytora cennika: formularz z definicji, walidacja liczb, zachowanie
 * struktury taryfy i lista zmian pokazywana przed publikacja wersji.
 */

import { describe, expect, it } from 'vitest';

import type { TariffDefinition } from '@/api/types';
import {
  applyDraft,
  describeChanges,
  draftFromDefinition,
  parsePrice,
  rateKey,
} from '@/lib/tariffEditor';

const PGE: TariffDefinition = {
  id: 'pge_g12w',
  name: 'PGE G12w',
  description: 'Oferta dwustrefowa.',
  valid_from: '2026-02-01',
  sources: ['Taryfa PGE 2026'],
  currency: 'PLN',
  prices_include_vat: true,
  co2_intensity_kg_per_kwh: 0.65,
  feed_in_price_pln_per_kwh: 0.35,
  fixed_fees: { network_fixed_monthly: 18.43, subscription_monthly: 5.54, trade_monthly: 0 },
  zones: { night: 'nocna', day_peak: 'dzienna' },
  price_sets: {
    standard: {
      label: 'Caly rok',
      rates: {
        night: { energy: 0.5271, distribution: 0.1039 },
        day_peak: { energy: 0.7221, distribution: 0.526 },
      },
    },
  },
  schedule: [
    {
      months: [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12],
      days: 'all',
      price_set: 'standard',
      hours: { night: ['22-6'], day_peak: ['6-22'] },
    },
  ],
};

describe('parsePrice', () => {
  it('accepts a decimal comma and rejects negatives and text', () => {
    expect(parsePrice('0,55')).toBe(0.55);
    expect(parsePrice('0')).toBe(0);
    expect(parsePrice('-1')).toBeNull();
    expect(parsePrice('abc')).toBeNull();
    expect(parsePrice(' ')).toBeNull();
  });
});

describe('applyDraft', () => {
  it('reproduces the definition when nothing changed', () => {
    const result = applyDraft(PGE, draftFromDefinition(PGE));

    expect(result.errors).toEqual({});
    expect(result.definition).toEqual(PGE);
    expect(describeChanges(PGE, result.definition!)).toEqual([]);
  });

  it('changes only prices and keeps zones and schedule', () => {
    const draft = draftFromDefinition(PGE);
    draft.rates.standard.night = { energy: '0,60', distribution: '0.1039' };
    draft.fixedFees.trade_monthly = '9.99';

    const { definition } = applyDraft(PGE, draft);

    expect(definition?.price_sets.standard.rates.night).toEqual({
      energy: 0.6,
      distribution: 0.1039,
    });
    expect(definition?.fixed_fees.trade_monthly).toBe(9.99);
    expect(definition?.schedule).toEqual(PGE.schedule);
    expect(definition?.zones).toEqual(PGE.zones);
    expect(describeChanges(PGE, definition!)).toEqual([
      'Oplata handlowa: 0 -> 9.99',
      'Caly rok / Nocna - energia: 0.5271 -> 0.6',
    ]);
  });

  it('reports invalid fields by key and returns no definition', () => {
    const draft = draftFromDefinition(PGE);
    draft.rates.standard.day_peak = { energy: '-0.1', distribution: '' };
    draft.feedIn = 'x';
    draft.validFrom = '01.07.2026';

    const result = applyDraft(PGE, draft);

    expect(result.definition).toBeNull();
    expect(Object.keys(result.errors).sort()).toEqual(
      [
        'feedIn',
        rateKey('standard', 'day_peak', 'distribution'),
        rateKey('standard', 'day_peak', 'energy'),
        'validFrom',
      ].sort(),
    );
  });
});
