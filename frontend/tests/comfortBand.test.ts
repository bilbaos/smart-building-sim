/**
 * Testy pasma komfortu z konfiguratora: walidacja granic i pola zadania do API.
 */

import { describe, expect, it } from 'vitest';

import { bandInput, resolveComfortBand } from '@/lib/comfortBand';

const BUILDING = { comfort_min_c: 20, comfort_max_c: 24.5 };

describe('bandInput', () => {
  it('uses a decimal comma', () => {
    expect(bandInput(20, 24.5)).toEqual({ min: '20', max: '24,5' });
  });
});

describe('resolveComfortBand', () => {
  it('sends no override for the building band', () => {
    expect(resolveComfortBand(bandInput(20, 24.5), BUILDING)).toEqual({
      override: {},
      error: null,
    });
  });

  it('sends both limits for a custom band', () => {
    const result = resolveComfortBand({ min: '21,5', max: '25' }, BUILDING);

    expect(result.error).toBeNull();
    expect(result.override).toEqual({ comfort_min_c: 21.5, comfort_max_c: 25 });
  });

  it('requires both limits', () => {
    expect(resolveComfortBand({ min: '21', max: '' }, BUILDING).error).toMatch(/obie granice/);
    expect(resolveComfortBand({ min: 'abc', max: '24' }, BUILDING).error).toMatch(/obie granice/);
  });

  it('rejects temperatures outside the allowed range', () => {
    expect(resolveComfortBand({ min: '15', max: '22' }, BUILDING).error).toMatch(/16-28/);
    expect(resolveComfortBand({ min: '22', max: '29' }, BUILDING).error).toMatch(/16-28/);
  });

  it('rejects a band narrower than 2 K', () => {
    const result = resolveComfortBand({ min: '22', max: '23,5' }, BUILDING);

    expect(result.error).toMatch(/co najmniej 2 K/);
    expect(result.override).toEqual({});
  });
});
