/**
 * Konfigurator przebiegu.
 *
 * Formularz jest budowany z katalogu backendu (scenariusze, taryfy, strategie), wiec
 * lista opcji nie jest powielona w kodzie interfejsu. Domyslna taryfa to TAURON G13s -
 * punkt odniesienia, z ktorym porownywane sa oferty PGE, Enea i Energa (to samo ziarno
 * i okres daja te same dane wejsciowe w kazdej taryfie). Uruchomic mozna dwie rzeczy:
 * pojedynczy przebieg (wsadowy albo na zywo) oraz porownanie pary scenariuszy na
 * wspolnych danych wejsciowych - to drugie jest wlasciwym eksperymentem pracy, dlatego
 * jest domyslnie wyroznione. Wybor najlepszej taryfy powtarza to porownanie w kazdej
 * taryfie i otwiera ich ranking.
 */

import { useEffect, useMemo, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';

import { api } from '@/api/client';
import type { ComparisonReport, SimulationMode } from '@/api/types';
import { PriceChart } from '@/components/charts/PriceChart';
import { Badge, Card, ErrorBanner, Loader, MetricCard } from '@/components/ui';
import { useAction, useResource } from '@/hooks/useAsync';
import {
  bandInput,
  COMFORT_LIMIT_MAX_C,
  COMFORT_LIMIT_MIN_C,
  type ComfortBandInput,
  type ComfortBandResult,
  resolveComfortBand,
} from '@/lib/comfortBand';
import { formatKw, formatNumber, formatPln, formatPrice, formatTemp } from '@/lib/format';
import { rankingQuery, rankTariffs } from '@/lib/tariffRanking';
import { tariffZoneNames } from '@/lib/zones';
import { useAuthStore } from '@/store/useAuthStore';
import { useSimulationStore } from '@/store/useSimulationStore';

const DAY_OPTIONS = [1, 3, 7, 14, 30];
const DEFAULT_TARIFF_ID = 'tauron_g13s';

export function Config() {
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const requestedScenario = searchParams.get('scenario');
  const startRun = useSimulationStore((state) => state.startRun);
  const rememberComparison = useAuthStore((state) => state.rememberComparison);

  const catalog = useResource(
    () => Promise.all([api.scenarios(), api.tariffs(), api.strategies()]),
    [],
  );

  const [scenarioId, setScenarioId] = useState('');
  const [tariffId, setTariffId] = useState('');
  const [strategy, setStrategy] = useState('');
  const [startDay, setStartDay] = useState('');
  const [days, setDays] = useState(7);
  const [seed, setSeed] = useState(0);
  const [mode, setMode] = useState<SimulationMode>('batch');
  const [speed, setSpeed] = useState(60);

  const scenarios = catalog.data?.[0] ?? [];
  const tariffs = useMemo(() => catalog.data?.[1] ?? [], [catalog.data]);
  const tariff = tariffs.find((item) => item.id === tariffId) ?? null;
  const strategies = catalog.data?.[2] ?? [];

  useEffect(() => {
    if (tariffs.length > 0 && !tariffId) {
      const fallback = tariffs.find((item) => item.id === DEFAULT_TARIFF_ID) ?? tariffs[0];
      setTariffId(fallback.id);
    }
  }, [tariffs, tariffId]);

  useEffect(() => {
    if (scenarios.length > 0 && !scenarioId) {
      // Kreator budynku przekierowuje tu z ?scenario=<id> zapisanego budynku.
      const requested = scenarios.find((item) => item.id === requestedScenario);
      setScenarioId((requested ?? scenarios[0]).id);
    }
  }, [scenarios, scenarioId, requestedScenario]);

  useEffect(() => {
    if (!strategy && strategies.length > 0) {
      const optimizing = strategies.find((item) => item.optimizing);
      setStrategy((optimizing ?? strategies[0]).id);
    }
  }, [strategies, strategy]);

  const scenario = useMemo(
    () => scenarios.find((item) => item.id === scenarioId) ?? null,
    [scenarios, scenarioId],
  );

  const [comfortInput, setComfortInput] = useState<ComfortBandInput>({ min: '', max: '' });
  useEffect(() => {
    if (scenario) {
      setComfortInput(bandInput(scenario.comfort_min_c, scenario.comfort_max_c));
    }
  }, [scenario]);
  const comfort: ComfortBandResult = scenario
    ? resolveComfortBand(comfortInput, scenario)
    : { override: {}, error: null };

  const curve = useResource(
    () => (tariffId ? api.tariffCurve(tariffId, startDay || undefined) : Promise.resolve(null)),
    [tariffId, startDay],
  );

  const simulation = useAction(() =>
    api.createSimulation({
      scenario_id: scenarioId,
      tariff_id: tariffId,
      strategy,
      start: startDay ? `${startDay}T00:00:00` : null,
      days,
      seed,
      mode,
      speed_minutes_per_second: speed,
      ...comfort.override,
    }),
  );

  const comparison = useAction(() =>
    api.createComparison({
      scenario_id: scenarioId,
      tariff_id: tariffId,
      start: startDay ? `${startDay}T00:00:00` : null,
      days,
      seed,
      ...comfort.override,
    }),
  );

  const [rankingProgress, setRankingProgress] = useState(0);
  const ranking = useAction(async () => {
    const reports: ComparisonReport[] = [];
    for (const [index, item] of tariffs.entries()) {
      setRankingProgress(index + 1);
      reports.push(
        await api.createComparison({
          scenario_id: scenarioId,
          tariff_id: item.id,
          start: startDay ? `${startDay}T00:00:00` : null,
          days,
          seed,
          ...comfort.override,
        }),
      );
    }
    return reports;
  });

  const ready = Boolean(scenarioId && tariffId && strategy) && comfort.error === null;
  const busy = simulation.pending || comparison.pending || ranking.pending;

  const runSimulation = async () => {
    const response = await simulation.run();
    if (!response) {
      return;
    }
    if (response.mode === 'live') {
      startRun(response.run_id);
      navigate(`/dashboard/${response.run_id}`);
    } else {
      navigate(`/dashboard/${response.run_id}`);
    }
  };

  const runComparison = async () => {
    const report = await comparison.run();
    if (report) {
      rememberComparison(report);
      navigate(`/comparison/${report.comparison_id}`);
    }
  };

  const runRanking = async () => {
    const reports = await ranking.run();
    if (reports && reports.length > 0) {
      reports.forEach(rememberComparison);
      const cheapest = rankTariffs(reports)[0].comparisonId;
      const ids = reports.map((item) => item.comparison_id);
      navigate(`/comparison/${cheapest}?${rankingQuery(ids)}`);
    }
  };

  if (catalog.loading) {
    return <Loader label="Wczytywanie katalogu scenariuszy i taryf..." />;
  }
  if (catalog.error) {
    return <ErrorBanner message={catalog.error} onRetry={catalog.reload} />;
  }

  return (
    <div className="space-y-6">
      <div className="grid gap-6 xl:grid-cols-[minmax(0,1fr)_360px]">
        <div className="space-y-6">
          <Card title="Budynek i taryfa">
            <div className="grid gap-4 sm:grid-cols-2">
              <label className="block">
                <span className="field-label">Scenariusz</span>
                <select
                  className="field-input"
                  value={scenarioId}
                  onChange={(event) => setScenarioId(event.target.value)}
                >
                  {scenarios.map((item) => (
                    <option key={item.id} value={item.id}>
                      {item.name}
                      {item.custom ? ' (wlasny)' : ''}
                    </option>
                  ))}
                </select>
              </label>

              <label className="block">
                <span className="field-label">Taryfa</span>
                <select
                  className="field-input"
                  value={tariffId}
                  onChange={(event) => setTariffId(event.target.value)}
                >
                  {tariffs.map((item) => (
                    <option key={item.id} value={item.id}>
                      {item.name}
                    </option>
                  ))}
                </select>
              </label>
            </div>

            {scenario && (
              <p className="mt-3 text-sm text-slate-400">
                {scenario.custom && (
                  <Badge className="mr-2 bg-sky-500/15 text-sky-300">wlasny</Badge>
                )}
                {scenario.description || 'Budynek utworzony w kreatorze.'}
              </p>
            )}
            {tariff && (
              <p className="mt-1 text-xs text-slate-500">
                {tariff.description}
                {tariff.version ? ` Cennik w wersji ${tariff.version}.` : ''} Oplaty stale{' '}
                {formatPln(tariff.fixed_fees_monthly_pln)}/mies.,
                emisyjnosc {formatNumber(tariff.co2_intensity_kg_per_kwh, 3)} kg CO2/kWh.
                {' '}Strefy: {tariffZoneNames(tariff.zone_labels)}.
              </p>
            )}
          </Card>

          <Card title="Okno symulacji">
            <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
              <label className="block">
                <span className="field-label">Poczatek</span>
                <input
                  type="date"
                  className="field-input"
                  value={startDay}
                  onChange={(event) => setStartDay(event.target.value)}
                />
                <span className="mt-1 block text-xs text-slate-500">
                  puste = zamkniete okno w przeszlosci (dane pomiarowe)
                </span>
              </label>

              <label className="block">
                <span className="field-label">Dlugosc</span>
                <select
                  className="field-input"
                  value={days}
                  onChange={(event) => setDays(Number(event.target.value))}
                >
                  {DAY_OPTIONS.map((value) => (
                    <option key={value} value={value}>
                      {value} {value === 1 ? 'dzien' : 'dni'}
                    </option>
                  ))}
                </select>
              </label>

              <label className="block">
                <span className="field-label">Ziarno losowosci</span>
                <input
                  type="number"
                  className="field-input"
                  min={0}
                  max={9999}
                  value={seed}
                  onChange={(event) => setSeed(Number(event.target.value))}
                />
                <span className="mt-1 block text-xs text-slate-500">
                  te same ziarno = te same zgloszenia i obecnosc
                </span>
              </label>

              <label className="block">
                <span className="field-label">Strategia</span>
                <select
                  className="field-input"
                  value={strategy}
                  onChange={(event) => setStrategy(event.target.value)}
                >
                  {strategies.map((item) => (
                    <option key={item.id} value={item.id}>
                      {item.name}
                    </option>
                  ))}
                </select>
              </label>
            </div>

            <div className="mt-4 flex flex-wrap items-end gap-4">
              <div>
                <span className="field-label">Tryb przebiegu</span>
                <div className="flex gap-1.5">
                  {(['batch', 'live'] as SimulationMode[]).map((option) => (
                    <button
                      key={option}
                      type="button"
                      onClick={() => setMode(option)}
                      className={`rounded-lg px-3 py-1.5 text-sm transition-colors ${
                        mode === option
                          ? 'bg-sky-500/20 text-sky-200'
                          : 'bg-slate-800 text-slate-300 hover:bg-slate-700'
                      }`}
                    >
                      {option === 'batch' ? 'Wsadowy' : 'Na zywo'}
                    </button>
                  ))}
                </div>
              </div>

              {mode === 'live' && (
                <label className="block w-40">
                  <span className="field-label">Tempo (min/s)</span>
                  <input
                    type="number"
                    className="field-input"
                    min={1}
                    max={3600}
                    value={speed}
                    onChange={(event) => setSpeed(Number(event.target.value))}
                  />
                </label>
              )}
            </div>
          </Card>

          <Card title="Uruchomienie">
            <div className="flex flex-wrap gap-3">
              <button
                type="button"
                className="btn-primary"
                disabled={!ready || busy}
                onClick={() => void runComparison()}
              >
                {comparison.pending ? 'Licze oba scenariusze...' : 'Porownaj z optymalizacja i bez'}
              </button>
              <button
                type="button"
                className="btn-secondary"
                disabled={!ready || busy}
                onClick={() => void runSimulation()}
              >
                {simulation.pending ? 'Uruchamiam...' : 'Pojedynczy przebieg'}
              </button>
              <button
                type="button"
                className="btn-secondary"
                disabled={!ready || busy || tariffs.length < 2}
                onClick={() => void runRanking()}
              >
                {ranking.pending
                  ? `Licze taryfe ${rankingProgress}/${tariffs.length}...`
                  : 'Wybierz najlepsza taryfe'}
              </button>
            </div>
            <p className="mt-3 text-xs text-slate-500">
              Porownanie uruchamia scenariusz bazowy i zoptymalizowany na jednym szeregu
              pogodowym, jednym profilu obecnosci i jednym planie zgloszen - roznica kosztu
              wynika wtedy wylacznie ze strategii sterowania. Wybor najlepszej taryfy powtarza
              to porownanie dla kazdej z {tariffs.length} taryf (niezaleznie od taryfy wybranej
              powyzej) i szereguje je wedlug kosztu z optymalizacja.
            </p>
            {(simulation.error || comparison.error || ranking.error) && (
              <div className="mt-3">
                <ErrorBanner
                  message={simulation.error ?? comparison.error ?? ranking.error ?? ''}
                />
              </div>
            )}
          </Card>
        </div>

        <div className="space-y-4">
          {scenario && (
            <div className="grid grid-cols-2 gap-4">
              <MetricCard
                label="Powierzchnia"
                value={`${formatNumber(scenario.floor_area_m2, 0)} m2`}
                hint={`${scenario.residents} domownikow`}
              />
              <MetricCard
                label="Moc przylacza"
                value={formatKw(scenario.grid_limit_kw, 1)}
                hint={`${scenario.device_count} urzadzen`}
              />
              <ComfortBandCard
                value={comfortInput}
                onChange={setComfortInput}
                buildingMinC={scenario.comfort_min_c}
                buildingMaxC={scenario.comfort_max_c}
                customized={comfort.error !== null || Object.keys(comfort.override).length > 0}
                error={comfort.error}
              />
              <MetricCard
                label="Wyposazenie"
                value={[
                  scenario.has_heat_pump ? 'PC' : null,
                  scenario.has_pv ? 'PV' : null,
                  scenario.has_battery ? 'magazyn' : null,
                ]
                  .filter(Boolean)
                  .join(' + ') || 'podstawowe'}
                hint={`${scenario.shiftable_ids.length} AGD, ${scenario.charger_ids.length} ladowarki`}
              />
            </div>
          )}

          <Card title="Krzywa cen wybranego dnia">
            {curve.loading && <Loader label="Wczytywanie cennika..." />}
            {curve.error && <ErrorBanner message={curve.error} onRetry={curve.reload} />}
            {curve.data && (
              <>
                <PriceChart points={curve.data.points} />
                <dl className="mt-3 space-y-1 text-sm">
                  <div className="flex justify-between">
                    <dt className="text-slate-400">Najtaniej</dt>
                    <dd className="font-mono text-emerald-300">{formatPrice(curve.data.min_total)}</dd>
                  </div>
                  <div className="flex justify-between">
                    <dt className="text-slate-400">Najdrozej</dt>
                    <dd className="font-mono text-rose-300">{formatPrice(curve.data.max_total)}</dd>
                  </div>
                  <div className="flex justify-between">
                    <dt className="text-slate-400">Srednia doby</dt>
                    <dd className="font-mono text-slate-200">{formatPrice(curve.data.average_total)}</dd>
                  </div>
                </dl>
                <p className="mt-2 text-xs text-slate-500">
                  {curve.data.season === 'winter' ? 'Sezon zimowy' : 'Sezon letni'},{' '}
                  {curve.data.day_type === 'workday' ? 'dzien roboczy' : 'dzien wolny'}.
                </p>
              </>
            )}
          </Card>
        </div>
      </div>
    </div>
  );
}

interface ComfortBandCardProps {
  value: ComfortBandInput;
  onChange: (value: ComfortBandInput) => void;
  buildingMinC: number;
  buildingMaxC: number;
  customized: boolean;
  error: string | null;
}

/** Pasmo temperatury wewnetrznej, w ktorym ma sie miescic przebieg. */
function ComfortBandCard({
  value,
  onChange,
  buildingMinC,
  buildingMaxC,
  customized,
  error,
}: ComfortBandCardProps) {
  const inputClass = 'field-input px-2 text-center font-mono';
  return (
    <div className="card">
      <p className="card-title">Pasmo komfortu [°C]</p>
      <div className="mt-2 flex items-center gap-1.5">
        <input
          className={inputClass}
          inputMode="decimal"
          aria-label="Dolna granica pasma komfortu"
          value={value.min}
          onChange={(event) => onChange({ ...value, min: event.target.value })}
        />
        <span className="text-slate-500">-</span>
        <input
          className={inputClass}
          inputMode="decimal"
          aria-label="Gorna granica pasma komfortu"
          value={value.max}
          onChange={(event) => onChange({ ...value, max: event.target.value })}
        />
      </div>
      {error && <p className="mt-1 text-xs text-rose-300">{error}</p>}
      <p className="mt-1 text-xs text-slate-500">
        budynek: {formatNumber(buildingMinC, 1)} - {formatTemp(buildingMaxC, 1)}
        {customized && (
          <button
            type="button"
            className="ml-1 text-sky-300 hover:underline"
            onClick={() => onChange(bandInput(buildingMinC, buildingMaxC))}
          >
            przywroc
          </button>
        )}
      </p>
      <p className="mt-1 text-xs text-slate-600">
        zakres {COMFORT_LIMIT_MIN_C}-{COMFORT_LIMIT_MAX_C} °C; nastawy przesuwaja sie do pasma
      </p>
    </div>
  );
}
