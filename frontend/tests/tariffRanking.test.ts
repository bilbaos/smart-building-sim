/** Testy rankingu taryf: kolejnosc wedlug kosztu z optymalizacja i zapis grupy w adresie. */

import { describe, expect, it } from 'vitest';

import type { ComparisonReport } from '@/api/types';
import { parseRanking, rankingQuery, rankTariffs } from '@/lib/tariffRanking';

function report(id: string, optimized: number, baseline: number): ComparisonReport {
  return {
    comparison_id: id,
    tariff_name: `Taryfa ${id}`,
    baseline: { cost: { total_pln: baseline } },
    optimized: { cost: { total_pln: optimized }, weighted_average_price_pln_per_kwh: 0.8 },
    savings: { cost_saving_pln: baseline - optimized },
  } as unknown as ComparisonReport;
}

describe('tariff ranking', () => {
  it('orders tariffs by optimized cost and measures the gap to the cheapest', () => {
    const rows = rankTariffs([report('a', 120, 150), report('b', 90, 100), report('c', 105, 140)]);

    expect(rows.map((row) => row.comparisonId)).toEqual(['b', 'c', 'a']);
    expect(rows.map((row) => row.overCheapestPln)).toEqual([0, 15, 30]);
    expect(rows[2].savingPln).toBe(30);
  });

  it('returns an empty ranking for no reports', () => {
    expect(rankTariffs([])).toEqual([]);
  });

  it('round-trips comparison ids through the query string', () => {
    const query = rankingQuery(['aa11', 'bb22']);

    expect(query).toBe('ranking=aa11,bb22');
    expect(parseRanking(new URLSearchParams(query).get('ranking'))).toEqual(['aa11', 'bb22']);
    expect(parseRanking(null)).toEqual([]);
  });
});
