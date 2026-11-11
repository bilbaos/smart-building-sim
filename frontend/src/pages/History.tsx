/**
 * Historia zapisanych przebiegow i porownan.
 *
 * Widok sluzy do pracy z seria eksperymentow: te same parametry uruchamiane na
 * kilku ziarnach daja rozklad wynikow, ktory dopiero razem jest wiarygodny. Dlatego
 * lista jest sortowalna po wskaznikach, a nie tylko po dacie, a kolumna komfortu
 * pozwala od razu odrzucic przebiegi, ktorych nie wolno uzyc we wnioskach.
 *
 * Backend zwraca wylacznie przebiegi zalogowanego konta (takze administratorowi -
 * przebiegi wszystkich uzytkownikow sa w panelu administratora). Przy kazdym
 * przebiegu widac wersje cennika, z ktora go policzono.
 */

import { useMemo, useState } from 'react';
import { Link } from 'react-router-dom';

import { api } from '@/api/client';
import type { ComparisonSummary, RunSummary } from '@/api/types';
import { Badge, Card, EmptyState, ErrorBanner, Loader } from '@/components/ui';
import { useAction, useResource } from '@/hooks/useAsync';
import { formatDateTime, formatKw, formatKwh, formatNumber, formatPln, formatPrice } from '@/lib/format';

type Tab = 'runs' | 'comparisons';
type RunSortKey = 'created_at' | 'total_cost_pln' | 'weighted_average_price_pln_per_kwh' | 'import_kwh';
type ComparisonSortKey = 'created_at' | 'cost_saving_pln' | 'cost_saving_percent' | 'annual_saving_pln';

const RUN_SORTS: Array<{ id: RunSortKey; label: string }> = [
  { id: 'created_at', label: 'Data' },
  { id: 'total_cost_pln', label: 'Koszt' },
  { id: 'weighted_average_price_pln_per_kwh', label: 'Cena srednioważona' },
  { id: 'import_kwh', label: 'Pobor energii' },
];

const COMPARISON_SORTS: Array<{ id: ComparisonSortKey; label: string }> = [
  { id: 'created_at', label: 'Data' },
  { id: 'cost_saving_pln', label: 'Oszczednosc' },
  { id: 'cost_saving_percent', label: 'Oszczednosc %' },
  { id: 'annual_saving_pln', label: 'W skali roku' },
];

export function History() {
  const [tab, setTab] = useState<Tab>('comparisons');

  return (
    <div className="space-y-6">
      <div className="flex gap-1.5">
        {(
          [
            { id: 'comparisons' as Tab, label: 'Porownania' },
            { id: 'runs' as Tab, label: 'Przebiegi' },
          ]
        ).map((item) => (
          <button
            key={item.id}
            type="button"
            onClick={() => setTab(item.id)}
            className={`rounded-lg px-3 py-1.5 text-sm transition-colors ${
              tab === item.id
                ? 'bg-sky-500/20 text-sky-200'
                : 'bg-slate-800 text-slate-300 hover:bg-slate-700'
            }`}
          >
            {item.label}
          </button>
        ))}
      </div>

      {tab === 'comparisons' ? <ComparisonHistory /> : <RunHistory />}
    </div>
  );
}

function ComparisonHistory() {
  const comparisons = useResource(() => api.listComparisons(100), []);
  const [sortKey, setSortKey] = useState<ComparisonSortKey>('created_at');
  const [onlyComparable, setOnlyComparable] = useState(false);

  const rows = useMemo(() => {
    const items = (comparisons.data ?? []).filter(
      (item) => !onlyComparable || item.comparable,
    );
    return sortDescending(items, sortKey);
  }, [comparisons.data, sortKey, onlyComparable]);

  if (comparisons.loading) {
    return <Loader label="Wczytywanie porownan..." />;
  }
  if (comparisons.error) {
    return <ErrorBanner message={comparisons.error} onRetry={comparisons.reload} />;
  }

  return (
    <Card
      title={`Porownania (${rows.length})`}
      action={
        <div className="flex items-center gap-3">
          <label className="flex items-center gap-2 text-xs text-slate-400">
            <input
              type="checkbox"
              className="accent-sky-500"
              checked={onlyComparable}
              onChange={(event) => setOnlyComparable(event.target.checked)}
            />
            tylko porownywalne
          </label>
          <SortPicker
            options={COMPARISON_SORTS}
            value={sortKey}
            onChange={(value) => setSortKey(value)}
          />
        </div>
      }
    >
      {rows.length === 0 ? (
        <EmptyState
          title="Brak porownan spelniajacych filtr"
          description="Zmien filtr albo uruchom nowe porownanie w konfiguratorze."
        />
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b border-slate-800 text-left text-xs uppercase tracking-wide text-slate-500">
                <th className="py-2 pr-3 font-medium">Uruchomiono</th>
                <th className="py-2 pr-3 font-medium">Scenariusz</th>
                <th className="py-2 pr-3 font-medium">Okno</th>
                <th className="py-2 pr-3 text-right font-medium">Oszczednosc</th>
                <th className="py-2 pr-3 text-right font-medium">Rocznie</th>
                <th className="py-2 pr-3 text-right font-medium">Redukcja ceny</th>
                <th className="py-2 pr-3 font-medium">Status</th>
                <th className="py-2" />
              </tr>
            </thead>
            <tbody>
              {rows.map((item) => (
                <tr key={item.id} className="border-b border-slate-800/60 last:border-0">
                  <td className="py-2 pr-3 text-slate-300">{formatDateTime(item.created_at)}</td>
                  <td className="py-2 pr-3 text-slate-300">
                    {item.scenario_id}
                    <span className="ml-1 text-xs text-slate-500">
                      {item.tariff_id}
                      {item.tariff_version ? ` v${item.tariff_version}` : ''}
                    </span>
                  </td>
                  <td className="py-2 pr-3 text-slate-400">
                    {formatNumber(item.days, 0)} dni, seed {item.seed}
                  </td>
                  <td className="py-2 pr-3 text-right font-mono text-emerald-300">
                    {formatPln(item.cost_saving_pln)}
                    <span className="ml-1 text-xs text-slate-500">
                      {formatNumber(item.cost_saving_percent, 1)}%
                    </span>
                  </td>
                  <td className="py-2 pr-3 text-right font-mono text-slate-200">
                    {formatPln(item.annual_saving_pln)}
                  </td>
                  <td className="py-2 pr-3 text-right font-mono text-slate-300">
                    {formatPrice(item.price_reduction_pln_per_kwh)}
                  </td>
                  <td className="py-2 pr-3">
                    <Badge
                      className={
                        item.comparable
                          ? 'bg-emerald-500/15 text-emerald-300'
                          : 'bg-amber-500/15 text-amber-300'
                      }
                    >
                      {item.comparable ? 'porownywalne' : 'z uwagami'}
                    </Badge>
                  </td>
                  <td className="py-2 text-right">
                    <div className="flex justify-end gap-1">
                      <Link className="btn-ghost text-xs" to={`/comparison/${item.id}`}>
                        Otworz
                      </Link>
                      <a className="btn-ghost text-xs" href={api.comparisonExportUrl(item.id)} download>
                        CSV
                      </a>
                      <a
                        className="btn-ghost text-xs"
                        href={api.comparisonExportUrl(item.id, 'json')}
                        download
                      >
                        JSON
                      </a>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
}

function RunHistory() {
  const runs = useResource(() => api.listRuns(100), []);
  const [sortKey, setSortKey] = useState<RunSortKey>('created_at');
  const [strategyFilter, setStrategyFilter] = useState('');
  const remove = useAction((runId: string) => api.deleteRun(runId));

  const strategies = useMemo(
    () => Array.from(new Set((runs.data ?? []).map((item) => item.strategy))).sort(),
    [runs.data],
  );

  const rows = useMemo(() => {
    const items = (runs.data ?? []).filter(
      (item) => !strategyFilter || item.strategy === strategyFilter,
    );
    return sortDescending(items, sortKey);
  }, [runs.data, sortKey, strategyFilter]);

  if (runs.loading) {
    return <Loader label="Wczytywanie przebiegow..." />;
  }
  if (runs.error) {
    return <ErrorBanner message={runs.error} onRetry={runs.reload} />;
  }

  return (
    <Card
      title={`Przebiegi (${rows.length})`}
      action={
        <div className="flex items-center gap-3">
          <select
            className="rounded-lg border border-slate-700 bg-slate-900 px-2 py-1 text-xs text-slate-200"
            value={strategyFilter}
            onChange={(event) => setStrategyFilter(event.target.value)}
            aria-label="Filtr strategii"
          >
            <option value="">wszystkie strategie</option>
            {strategies.map((item) => (
              <option key={item} value={item}>
                {item}
              </option>
            ))}
          </select>
          <SortPicker options={RUN_SORTS} value={sortKey} onChange={(value) => setSortKey(value)} />
        </div>
      }
    >
      {remove.error && <ErrorBanner message={remove.error} onRetry={remove.reset} />}

      {rows.length === 0 ? (
        <EmptyState
          title="Brak przebiegow"
          description="Uruchom symulacje w konfiguratorze - kazdy przebieg zapisuje sie automatycznie."
        />
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b border-slate-800 text-left text-xs uppercase tracking-wide text-slate-500">
                <th className="py-2 pr-3 font-medium">Uruchomiono</th>
                <th className="py-2 pr-3 font-medium">Etykieta</th>
                <th className="py-2 pr-3 font-medium">Strategia</th>
                <th className="py-2 pr-3 text-right font-medium">Koszt</th>
                <th className="py-2 pr-3 text-right font-medium">Cena sr.</th>
                <th className="py-2 pr-3 text-right font-medium">Pobor</th>
                <th className="py-2 pr-3 text-right font-medium">Szczyt</th>
                <th className="py-2 pr-3 font-medium">Komfort</th>
                <th className="py-2" />
              </tr>
            </thead>
            <tbody>
              {rows.map((item) => (
                <tr key={item.id} className="border-b border-slate-800/60 last:border-0">
                  <td className="py-2 pr-3 text-slate-300">{formatDateTime(item.created_at)}</td>
                  <td className="py-2 pr-3 text-slate-300">
                    {item.label || item.scenario_id}
                    <span className="ml-1 text-xs text-slate-500">
                      {formatNumber(item.days, 0)} dni, seed {item.seed}
                    </span>
                  </td>
                  <td className="py-2 pr-3 text-slate-400">
                    {item.strategy}
                    <span className="ml-1 text-xs text-slate-500">
                      {item.tariff_id}
                      {item.tariff_version ? ` v${item.tariff_version}` : ''}
                    </span>
                  </td>
                  <td className="py-2 pr-3 text-right font-mono text-slate-200">
                    {formatPln(item.total_cost_pln)}
                  </td>
                  <td className="py-2 pr-3 text-right font-mono text-slate-300">
                    {formatPrice(item.weighted_average_price_pln_per_kwh)}
                  </td>
                  <td className="py-2 pr-3 text-right font-mono text-slate-300">
                    {formatKwh(item.import_kwh)}
                  </td>
                  <td className="py-2 pr-3 text-right font-mono text-slate-300">
                    {formatKw(item.peak_grid_import_kw)}
                  </td>
                  <td className="py-2 pr-3">
                    <Badge
                      className={
                        item.comfort_acceptable
                          ? 'bg-emerald-500/15 text-emerald-300'
                          : 'bg-rose-500/15 text-rose-300'
                      }
                    >
                      {item.comfort_acceptable ? 'ok' : 'naruszenia'}
                    </Badge>
                  </td>
                  <td className="py-2 text-right">
                    <div className="flex justify-end gap-1">
                      <Link className="btn-ghost text-xs" to={`/dashboard/${item.id}`}>
                        Otworz
                      </Link>
                      <a className="btn-ghost text-xs" href={api.runExportUrl(item.id)} download>
                        CSV
                      </a>
                      <a
                        className="btn-ghost text-xs"
                        href={api.runExportUrl(item.id, 'json')}
                        download
                      >
                        JSON
                      </a>
                      <button
                        type="button"
                        className="btn-ghost text-xs text-rose-300"
                        disabled={remove.pending}
                        onClick={() => {
                          void remove.run(item.id).then(() => runs.reload());
                        }}
                      >
                        Usun
                      </button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
}

function SortPicker<T extends string>({
  options,
  value,
  onChange,
}: {
  options: Array<{ id: T; label: string }>;
  value: T;
  onChange: (value: T) => void;
}) {
  return (
    <select
      className="rounded-lg border border-slate-700 bg-slate-900 px-2 py-1 text-xs text-slate-200"
      value={value}
      onChange={(event) => onChange(event.target.value as T)}
      aria-label="Sortowanie"
    >
      {options.map((option) => (
        <option key={option.id} value={option.id}>
          sortuj: {option.label}
        </option>
      ))}
    </select>
  );
}

/** Sortowanie malejaco po wybranym polu; daty porownywane sa jako znaczniki czasu. */
function sortDescending<T extends RunSummary | ComparisonSummary, K extends keyof T>(
  items: T[],
  key: K,
): T[] {
  return [...items].sort((left, right) => {
    const a = left[key];
    const b = right[key];
    if (typeof a === 'number' && typeof b === 'number') {
      return b - a;
    }
    return new Date(String(b)).getTime() - new Date(String(a)).getTime();
  });
}
