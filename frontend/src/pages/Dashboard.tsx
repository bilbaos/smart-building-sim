/**
 * Podglad przebiegu: na zywo albo po zakonczeniu.
 *
 * Ten sam widok obsluguje oba przypadki, bo pokazuje te same wielkosci - roznica jest
 * tylko w zrodle danych. Przebieg trwajacy zasila go telemetria WebSocket (stan
 * urzadzen i ostatnia probka), przebieg zakonczony - szeregiem czasowym i raportem z
 * bazy. Dzieki temu odswiezenie strony w trakcie symulacji nie gubi kontekstu.
 */

import { useEffect, useMemo, useState } from 'react';
import { Link, useParams } from 'react-router-dom';

import { api } from '@/api/client';
import type { LiveRunView, RunReport, TickSample } from '@/api/types';
import { PowerChart } from '@/components/charts/PowerChart';
import { PriceChart } from '@/components/charts/PriceChart';
import { TemperatureChart } from '@/components/charts/TemperatureChart';
import { ControlPanel } from '@/components/ControlPanel';
import { HousePlan } from '@/components/HousePlan';
import {
  ComfortPanel,
  CostPanel,
  DeviceEnergyPanel,
  EnergyPanel,
} from '@/components/ReportPanels';
import { Badge, Card, EmptyState, ErrorBanner, Loader, MetricCard, ProgressBar } from '@/components/ui';
import { useAction, useInterval, useResource } from '@/hooks/useAsync';
import { useSimulationSocket } from '@/hooks/useSimulationSocket';
import { formatDateTime, formatKw, formatKwh, formatPln, formatPrice, formatTemp } from '@/lib/format';
import { zoneLabel, zoneLabelsFromPoints, zoneStyle } from '@/lib/zones';
import { useSimulationStore } from '@/store/useSimulationStore';

const STATUS_LABELS: Record<string, string> = {
  running: 'Trwa',
  paused: 'Wstrzymany',
  finished: 'Zakonczony',
  stopped: 'Zatrzymany',
  error: 'Blad',
};

const WEATHER_SOURCE_LABELS: Record<string, string> = {
  'open-meteo': 'Open-Meteo',
  synthetic: 'syntetyczna',
  perfect: 'idealna (pogoda rzeczywista)',
};

/** Odstep odpytywania stanu przebiegu na zywo - telemetria idzie WebSocketem, tu tylko postep. */
const STATUS_POLL_MS = 4000;

export function Dashboard() {
  const params = useParams<{ runId?: string }>();
  const storeRunId = useSimulationStore((state) => state.runId);
  const runId = params.runId ?? storeRunId;

  if (!runId) {
    return (
      <EmptyState
        title="Brak wybranego przebiegu"
        description="Uruchom symulacje w konfiguratorze albo wybierz przebieg w historii."
      />
    );
  }

  return <RunView runId={runId} />;
}

function RunView({ runId }: { runId: string }) {
  const startRun = useSimulationStore((state) => state.startRun);
  const storeRunId = useSimulationStore((state) => state.runId);
  const liveSamples = useSimulationStore((state) => state.samples);
  const liveDevices = useSimulationStore((state) => state.devices);
  const liveError = useSimulationStore((state) => state.error);

  const [selectedDeviceId, setSelectedDeviceId] = useState<string | null>(null);

  // Przebieg na zywo istnieje tylko w pamieci serwera - brak wpisu oznacza przebieg
  // wsadowy albo juz zwolniony, wiec widok przechodzi na dane z bazy.
  const status = useResource<LiveRunView | null>(
    () => api.runStatus(runId).catch(() => null),
    [runId],
  );
  const live = status.data;
  const isLive = live !== null && live.status === 'running';

  useEffect(() => {
    if (isLive && storeRunId !== runId) {
      startRun(runId);
    }
  }, [isLive, runId, storeRunId, startRun]);

  useSimulationSocket(isLive ? runId : null);
  useInterval(status.reload, isLive ? STATUS_POLL_MS : null);

  const stored = useResource<{ report: RunReport | null; samples: TickSample[] }>(
    async () => {
      if (isLive) {
        return { report: null, samples: [] };
      }
      const [report, samples] = await Promise.all([
        api.runReport(runId).catch(() => null),
        api.runTimeseries(runId).catch(() => [] as TickSample[]),
      ]);
      return { report, samples };
    },
    [runId, isLive],
  );

  const scenarios = useResource(() => api.scenarios(), []);

  const report = stored.data?.report ?? live?.report ?? null;
  const samples = isLive ? liveSamples : (stored.data?.samples ?? []);
  const lastSample = samples.length > 0 ? samples[samples.length - 1] : live?.last_sample ?? null;
  const devices = isLive ? liveDevices : [];

  const scenarioId = live?.scenario_id ?? report?.scenario_id ?? '';
  const scenario = useMemo(
    () => (scenarios.data ?? []).find((item) => item.id === scenarioId) ?? null,
    [scenarios.data, scenarioId],
  );

  const day = lastSample?.timestamp.slice(0, 10);
  const tariffId = live?.tariff_id ?? report?.tariff_id ?? '';
  const curve = useResource(
    () => (tariffId ? api.tariffCurve(tariffId, day) : Promise.resolve(null)),
    [tariffId, day],
  );
  const zoneLabels = useMemo(() => zoneLabelsFromPoints(curve.data?.points ?? []), [curve.data]);

  const setSpeed = useAction((value: number) => api.setSpeed(runId, value));
  const stop = useAction(() => api.stopRun(runId));

  const selectedDevice = useMemo(
    () => devices.find((item) => item.id === selectedDeviceId) ?? null,
    [devices, selectedDeviceId],
  );

  // Wskaznik ladowania tylko przed pierwszymi danymi - zastapienie nim calej strony
  // w trakcie przebiegu gubiloby pozycje przewijania.
  const nothingToShow = !isLive && !report && samples.length === 0;
  if (status.loading || (stored.loading && nothingToShow)) {
    return <Loader label="Wczytywanie przebiegu..." />;
  }
  if (nothingToShow) {
    return (
      <div className="space-y-4">
        <ErrorBanner
          message={`Nie znaleziono danych przebiegu ${runId}.`}
          onRetry={() => {
            status.reload();
            stored.reload();
          }}
        />
        <Link className="btn-ghost" to="/history">
          Przejdz do historii
        </Link>
      </div>
    );
  }

  const statusLabel = STATUS_LABELS[live?.status ?? 'finished'] ?? (live?.status ?? 'zakonczony');

  return (
    <div className="space-y-6">
      <Card>
        <div className="flex flex-wrap items-center gap-x-6 gap-y-3">
          <div>
            <div className="flex items-center gap-2">
              <h2 className="text-sm font-semibold text-slate-100">
                {report?.label || live?.strategy || 'Przebieg'}
              </h2>
              <Badge
                className={
                  isLive ? 'bg-emerald-500/15 text-emerald-300' : 'bg-slate-800 text-slate-300'
                }
              >
                {statusLabel}
              </Badge>
            </div>
            <p className="mt-1 text-xs text-slate-500">
              {scenario?.name ?? scenarioId} - {report?.tariff_name ?? tariffId} - strategia{' '}
              {report?.strategy ?? live?.strategy}
              {report && (
                <>
                  {' '}
                  - pogoda {WEATHER_SOURCE_LABELS[report.weather_source] ?? report.weather_source},
                  prognoza planera{' '}
                  {WEATHER_SOURCE_LABELS[report.forecast_source] ?? report.forecast_source}
                </>
              )}
            </p>
          </div>

          {lastSample && (
            <div className="text-xs text-slate-400">
              Czas symulacji
              <p className="font-mono text-sm text-slate-200">{formatDateTime(lastSample.timestamp)}</p>
            </div>
          )}

          <div className="ml-auto flex items-center gap-3">
            <a className="btn-ghost text-xs" href={api.runExportUrl(runId)} download>
              Eksport CSV
            </a>
            <a className="btn-ghost text-xs" href={api.runExportUrl(runId, 'json')} download>
              Eksport JSON
            </a>
          </div>
        </div>

        {live && live.status === 'running' && (
          <div className="mt-3">
            <ProgressBar value={live.progress} label="Postep symulacji" />
          </div>
        )}
        {live?.error && (
          <div className="mt-3">
            <ErrorBanner message={live.error} />
          </div>
        )}
        {liveError && isLive && (
          <div className="mt-3">
            <ErrorBanner message={liveError} />
          </div>
        )}
      </Card>

      {lastSample && (
        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-5">
          <MetricCard
            label="Koszt narastajaco"
            value={formatPln(lastSample.cumulative_cost_pln)}
            hint={`pobor ${formatKwh(lastSample.cumulative_import_kwh)}`}
          />
          <MetricCard
            label="Cena biezaca"
            value={formatPrice(lastSample.price_total)}
            hint={`strefa ${zoneLabel(lastSample.zone, zoneLabels).toLowerCase()}`}
            accent={zoneStyle(lastSample.zone).cheap ? 'positive' : 'warning'}
          />
          <MetricCard
            label="Moc pobierana"
            value={formatKw(lastSample.grid_import_kw)}
            hint={
              lastSample.generation_kw > 0
                ? `produkcja ${formatKw(lastSample.generation_kw)}`
                : `obciazenie ${formatKw(lastSample.load_kw)}`
            }
          />
          <MetricCard
            label="Temperatura w domu"
            value={formatTemp(lastSample.indoor_temp_c)}
            hint={`na zewnatrz ${formatTemp(lastSample.outdoor_temp_c)}`}
          />
          <MetricCard
            label="Ciepla woda"
            value={formatTemp(lastSample.dhw_temp_c)}
            hint={`w domu ${lastSample.occupants_home} os.`}
          />
        </div>
      )}

      <div className="grid gap-6 xl:grid-cols-[minmax(0,1fr)_340px]">
        <div className="space-y-6">
          <Card title="Moc i cena">
            {samples.length > 0 ? (
              <PowerChart samples={samples} zoneLabels={zoneLabels} />
            ) : (
              <EmptyState
                title="Brak probek"
                description="Wykres pojawi sie po pierwszych krokach symulacji."
              />
            )}
          </Card>

          <Card title="Temperatury">
            {samples.length > 0 ? (
              <TemperatureChart
                samples={samples}
                comfortMin={
                  live?.comfort_min_c ?? report?.comfort_min_c ?? scenario?.comfort_min_c ?? 20
                }
                comfortMax={
                  live?.comfort_max_c ?? report?.comfort_max_c ?? scenario?.comfort_max_c ?? 24
                }
              />
            ) : (
              <EmptyState
                title="Brak probek"
                description="Wykres pojawi sie po pierwszych krokach symulacji."
              />
            )}
          </Card>

          {isLive && (
            <div>
              <h3 className="mb-3 text-sm font-semibold text-slate-200">Rzut mieszkania</h3>
              <HousePlan
                devices={devices}
                selectedId={selectedDeviceId}
                onSelect={setSelectedDeviceId}
              />
            </div>
          )}
        </div>

        <div className="space-y-4">
          {curve.data && (
            <Card title="Cennik doby">
              <PriceChart
                points={curve.data.points}
                currentHour={lastSample ? new Date(lastSample.timestamp).getHours() : undefined}
                height={180}
              />
            </Card>
          )}

          {isLive && live && (
            <ControlPanel
              runId={runId}
              running
              speedMinutesPerSecond={live.speed_minutes_per_second}
              device={selectedDevice}
              onSpeedChange={(value) => {
                void setSpeed.run(value).then(() => status.reload());
              }}
              onStop={() => {
                void stop.run().then(() => status.reload());
              }}
            />
          )}

          {report && (
            <>
              <CostPanel report={report} />
              <EnergyPanel report={report} />
              <ComfortPanel report={report} />
              <DeviceEnergyPanel report={report} />
            </>
          )}

          {!report && isLive && (
            <Card title="Raport">
              <p className="text-sm text-slate-500">
                Raport z rozbiciem kosztow i metrykami komfortu powstaje po zakonczeniu
                przebiegu.
              </p>
            </Card>
          )}
        </div>
      </div>
    </div>
  );
}
