/**
 * Ranking taryf: to samo porownanie (budynek, okno, ziarno) policzone w kazdej taryfie.
 *
 * Dane wejsciowe przebiegow zaleza tylko od budynku, okresu i ziarna, wiec porownania
 * roznia sie wylacznie cennikiem. O kolejnosci decyduje koszt przebiegu z optymalizacja -
 * tyle zaplaciloby gospodarstwo sterowane przez system. Grupa porownan jest zapisana
 * w adresie widoku (``?ranking=id1,id2,...``), wiec nie wymaga osobnego zapisu w bazie.
 */

import type { ComparisonReport } from '@/api/types';

export const RANKING_PARAM = 'ranking';

export interface TariffRankingRow {
  comparisonId: string;
  tariffName: string;
  optimizedCostPln: number;
  baselineCostPln: number;
  savingPln: number;
  averagePricePlnPerKwh: number;
  /** Ile drozej od najtanszej taryfy (0 dla zwyciezcy). */
  overCheapestPln: number;
}

export function rankTariffs(reports: ComparisonReport[]): TariffRankingRow[] {
  const sorted = [...reports].sort(
    (a, b) => a.optimized.cost.total_pln - b.optimized.cost.total_pln,
  );
  const cheapest = sorted[0]?.optimized.cost.total_pln ?? 0;
  return sorted.map((report) => ({
    comparisonId: report.comparison_id,
    tariffName: report.tariff_name,
    optimizedCostPln: report.optimized.cost.total_pln,
    baselineCostPln: report.baseline.cost.total_pln,
    savingPln: report.savings.cost_saving_pln,
    averagePricePlnPerKwh: report.optimized.weighted_average_price_pln_per_kwh,
    overCheapestPln: report.optimized.cost.total_pln - cheapest,
  }));
}

/** Identyfikatory porownan nie zawieraja przecinkow, wiec wystarczy prosta lista. */
export function rankingQuery(comparisonIds: string[]): string {
  return `${RANKING_PARAM}=${comparisonIds.join(',')}`;
}

export function parseRanking(value: string | null): string[] {
  return (value ?? '')
    .split(',')
    .map((item) => item.trim())
    .filter(Boolean);
}
