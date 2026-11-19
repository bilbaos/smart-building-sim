/**
 * Widok porownawczy: scenariusz bez optymalizacji obok scenariusza z optymalizacja.
 *
 * Uklad jest podporzadkowany jednemu pytaniu pracy - ile daje sterowanie swiadome
 * taryfy przy zachowanym komforcie. Dlatego na gorze stoi kwota i redukcja ceny
 * srednioważonej, pod nia przebieg kosztu narastajacego (widac na nim, w ktorych
 * godzinach powstaje roznica), a dopiero na koncu pelne raporty obu przebiegow.
 * Po wyborze najlepszej taryfy nad porownaniem stoi ranking taryf.
 */

import { useMemo, useState } from 'react';
import { useNavigate, useParams, useSearchParams } from 'react-router-dom';

import { api } from '@/api/client';
import type { ComparisonReport, TickSample } from '@/api/types';
import { ComparisonChart, type ComparisonMetric } from '@/components/charts/ComparisonChart';
import {
  ComfortPanel,
  CostPanel,
  DeviceEnergyPanel,
  EnergyPanel,
} from '@/components/ReportPanels';
import { SavingsPanel } from '@/components/SavingsPanel';
import { Badge, Card, EmptyState, ErrorBanner, Loader } from '@/components/ui';
import { useResource } from '@/hooks/useAsync';
import { canUseHistory } from '@/lib/access';
import { formatDay, formatKw, formatPln, formatPrice, formatTemp } from '@/lib/format';
import { parseRanking, RANKING_PARAM, rankTariffs } from '@/lib/tariffRanking';
import { useAuthStore } from '@/store/useAuthStore';

const METRICS: Array<{ id: ComparisonMetric; label: string; format: (value: number) => string }> = [
  { id: 'cost', label: 'Koszt narastajaco', format: formatPln },
  { id: 'power', label: 'Moc pobierana', format: (value) => formatKw(value) },
  { id: 'indoor', label: 'Temperatura w domu', format: (value) => formatTemp(value) },
];

export function Comparison() {
  const params = useParams<{ comparisonId?: string }>();
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const rankingIds = parseRanking(searchParams.get(RANKING_PARAM));

  const role = useAuthStore((state) => state.me?.role ?? 'guest');
  const sessionComparisons = useAuthStore((state) => state.sessionComparisons);
  const withHistory = canUseHistory(role);

  // Gosc nie ma historii w bazie - lista to porownania uruchomione w tej sesji.
  const saved = useResource(
    () => (withHistory ? api.listComparisons(50) : Promise.resolve(sessionComparisons)),
    [withHistory, sessionComparisons.length],
  );
  const selectedId = params.comparisonId ?? saved.data?.[0]?.id ?? '';

  const comparison = useResource<ComparisonReport | null>(
    () => (selectedId ? api.comparison(selectedId) : Promise.resolve(null)),
    [selectedId],
  );

  if (saved.loading) {
    return <Loader label="Wczytywanie zapisanych porownan..." />;
  }
  if (saved.error) {
    return <ErrorBanner message={saved.error} onRetry={saved.reload} />;
  }
  if ((saved.data ?? []).length === 0 && !params.comparisonId) {
    return (
      <EmptyState
        title={withHistory ? 'Brak zapisanych porownan' : 'Brak porownan w tej sesji'}
        description={
          withHistory
            ? 'Uruchom porownanie w konfiguratorze - oba scenariusze zostana policzone na tych samych danych wejsciowych.'
            : 'Gosc widzi tylko porownania uruchomione w biezacej sesji. Wyniki zachowasz, pobierajac je jako CSV lub JSON.'
        }
      />
    );
  }

  return (
    <div className="space-y-6">
      {(saved.data ?? []).length > 0 && (
        <Card title="Wybor porownania">
          <select
            className="field-input max-w-2xl"
            value={selectedId}
            onChange={(event) => navigate(`/comparison/${event.target.value}`)}
          >
            {(saved.data ?? []).map((item) => (
              <option key={item.id} value={item.id}>
                {formatDay(item.start)} - {item.scenario_id} / {item.tariff_id} - oszczednosc{' '}
                {formatPln(item.cost_saving_pln)} ({item.cost_saving_percent.toFixed(1)}%)
                {item.comparable ? '' : ' [wymaga komentarza]'}
              </option>
            ))}
          </select>
        </Card>
      )}

      {rankingIds.length > 0 && <TariffRanking ids={rankingIds} selectedId={selectedId} />}

      {comparison.loading && <Loader label="Wczytywanie raportu porownawczego..." />}
      {comparison.error && <ErrorBanner message={comparison.error} onRetry={comparison.reload} />}
      {comparison.data && <ComparisonView comparison={comparison.data} />}
    </div>
  );
}

/** Ranking porownan tego samego budynku i okna w roznych taryfach; wiersz otwiera porownanie. */
function TariffRanking({ ids, selectedId }: { ids: string[]; selectedId: string }) {
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const reports = useResource(() => Promise.all(ids.map((id) => api.comparison(id))), ids);
  const rows = useMemo(() => rankTariffs(reports.data ?? []), [reports.data]);

  return (
    <Card title="Ranking taryf">
      {reports.loading && <Loader label="Wczytywanie porownan taryf..." />}
      {reports.error && <ErrorBanner message={reports.error} onRetry={reports.reload} />}
      {rows.length > 0 && (
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b border-slate-800 text-left text-xs uppercase tracking-wide text-slate-500">
                <th className="py-2 pr-3 font-medium">#</th>
                <th className="py-2 pr-3 font-medium">Taryfa</th>
                <th className="py-2 pr-3 text-right font-medium">Z optymalizacja</th>
                <th className="py-2 pr-3 text-right font-medium">Bez optymalizacji</th>
                <th className="py-2 pr-3 text-right font-medium">Oszczednosc</th>
                <th className="py-2 pr-3 text-right font-medium">Srednia cena</th>
                <th className="py-2 text-right font-medium">Drozej od najtanszej</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row, index) => (
                <tr
                  key={row.comparisonId}
                  onClick={() =>
                    navigate({
                      pathname: `/comparison/${row.comparisonId}`,
                      search: searchParams.toString(),
                    })
                  }
                  className={`cursor-pointer border-b border-slate-800/60 last:border-0 hover:bg-slate-800/40 ${
                    row.comparisonId === selectedId ? 'bg-sky-500/10' : ''
                  }`}
                >
                  <td className="py-2 pr-3 font-mono text-slate-400">{index + 1}</td>
                  <td className="py-2 pr-3 text-slate-200">
                    {row.tariffName}
                    {index === 0 && (
                      <Badge className="ml-2 bg-emerald-500/15 text-emerald-300">najtansza</Badge>
                    )}
                  </td>
                  <td className="py-2 pr-3 text-right font-mono text-slate-100">
                    {formatPln(row.optimizedCostPln)}
                  </td>
                  <td className="py-2 pr-3 text-right font-mono text-slate-400">
                    {formatPln(row.baselineCostPln)}
                  </td>
                  <td className="py-2 pr-3 text-right font-mono text-emerald-300">
                    {formatPln(row.savingPln)}
                  </td>
                  <td className="py-2 pr-3 text-right font-mono text-slate-300">
                    {formatPrice(row.averagePricePlnPerKwh)}
                  </td>
                  <td className="py-2 text-right font-mono text-rose-300">
                    {index === 0 ? '-' : `+${formatPln(row.overCheapestPln)}`}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="mt-2 text-xs text-slate-500">
            Wszystkie taryfy policzono dla tego samego budynku, okna i ziarna. Kolejnosc wedlug
            kosztu z optymalizacja; kliknij wiersz, aby zobaczyc pelne porownanie taryfy.
          </p>
        </div>
      )}
    </Card>
  );
}

function ComparisonView({ comparison }: { comparison: ComparisonReport }) {
  const [metric, setMetric] = useState<ComparisonMetric>('cost');

  const series = useResource<{ baseline: TickSample[]; optimized: TickSample[] }>(async () => {
    const [baseline, optimized] = await Promise.all([
      api.runTimeseries(comparison.baseline.run_id).catch(() => [] as TickSample[]),
      api.runTimeseries(comparison.optimized.run_id).catch(() => [] as TickSample[]),
    ]);
    return { baseline, optimized };
  }, [comparison.comparison_id]);

  const active = useMemo(
    () => METRICS.find((item) => item.id === metric) ?? METRICS[0],
    [metric],
  );

  return (
    <div className="space-y-6">
      <SavingsPanel comparison={comparison} />

      <Card
        title="Przebieg w czasie"
        action={
          <div className="flex flex-wrap gap-1.5">
            {METRICS.map((item) => (
              <button
                key={item.id}
                type="button"
                onClick={() => setMetric(item.id)}
                className={`rounded-lg px-2.5 py-1 text-xs transition-colors ${
                  metric === item.id
                    ? 'bg-sky-500/20 text-sky-200'
                    : 'bg-slate-800 text-slate-300 hover:bg-slate-700'
                }`}
              >
                {item.label}
              </button>
            ))}
          </div>
        }
      >
        {series.loading && <Loader label="Wczytywanie szeregow czasowych..." />}
        {series.data && series.data.baseline.length > 0 ? (
          <ComparisonChart
            baseline={series.data.baseline}
            optimized={series.data.optimized}
            metric={metric}
            format={active.format}
          />
        ) : (
          !series.loading && (
            <EmptyState
              title="Brak szeregow czasowych"
              description="Przebiegi zostaly usuniete z historii albo zapisano tylko ich raporty."
            />
          )
        )}
      </Card>

      <div className="grid gap-6 lg:grid-cols-2">
        <div className="space-y-4">
          <h3 className="text-sm font-semibold text-rose-300">Bez optymalizacji</h3>
          <CostPanel report={comparison.baseline} />
          <EnergyPanel report={comparison.baseline} />
          <ComfortPanel report={comparison.baseline} />
          <DeviceEnergyPanel report={comparison.baseline} />
        </div>
        <div className="space-y-4">
          <h3 className="text-sm font-semibold text-emerald-300">Z optymalizacja</h3>
          <CostPanel report={comparison.optimized} />
          <EnergyPanel report={comparison.optimized} />
          <ComfortPanel report={comparison.optimized} />
          <DeviceEnergyPanel report={comparison.optimized} />
        </div>
      </div>

      <Card title="Eksport">
        <div className="flex flex-wrap gap-3">
          <a
            className="btn-secondary"
            href={api.comparisonExportUrl(comparison.comparison_id)}
            download
          >
            Zestawienie porownania (CSV)
          </a>
          <a
            className="btn-secondary"
            href={api.comparisonExportUrl(comparison.comparison_id, 'json')}
            download
          >
            Pelny raport (JSON)
          </a>
          <a className="btn-ghost" href={api.runExportUrl(comparison.baseline.run_id)} download>
            Szereg czasowy - bez optymalizacji
          </a>
          <a className="btn-ghost" href={api.runExportUrl(comparison.optimized.run_id)} download>
            Szereg czasowy - z optymalizacja
          </a>
        </div>
        <p className="mt-2 text-xs text-slate-500">
          Pliki CSV/JSON trafiaja na Twoj komputer - to jedyny sposob zachowania wynikow sesji
          goscia.
        </p>
      </Card>
    </div>
  );
}
