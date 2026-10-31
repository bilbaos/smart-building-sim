/**
 * Klient HTTP backendu.
 *
 * Wszystkie adresy sa wzgledne - w trybie deweloperskim obsluguje je proxy Vite,
 * a w kontenerze serwer statyczny. Bledy HTTP sa zamieniane na ``ApiError`` z
 * czytelnym komunikatem, ktory interfejs moze pokazac uzytkownikowi wprost.
 */

import type {
  BuildingDraft,
  BuildingPreview,
  BuildingView,
  CatalogDevice,
  CatalogDeviceCreate,
  CategoryDescription,
  ComparisonReport,
  ComparisonRequest,
  ComparisonSummary,
  LiveRunView,
  RunReport,
  RunSummary,
  ScenarioSummary,
  SimulationRequest,
  SimulationResponse,
  StrategyView,
  TariffCurve,
  TariffSummary,
  TickSample,
} from './types';

const API_PREFIX = '/api';

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
    this.name = 'ApiError';
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_PREFIX}${path}`, {
    headers: { 'Content-Type': 'application/json', ...(init?.headers ?? {}) },
    ...init,
  });

  if (!response.ok) {
    throw new ApiError(await readError(response), response.status);
  }
  if (response.status === 204) {
    return undefined as T;
  }
  return (await response.json()) as T;
}

interface ValidationIssue {
  loc?: (string | number)[];
  msg?: string;
}

async function readError(response: Response): Promise<string> {
  try {
    const payload = (await response.json()) as { detail?: string | ValidationIssue[] };
    if (typeof payload.detail === 'string' && payload.detail) {
      return payload.detail;
    }
    // Blad walidacji FastAPI (422) to lista problemow z polozeniem pola.
    if (Array.isArray(payload.detail) && payload.detail.length > 0) {
      return payload.detail
        .map((issue) => {
          const field = (issue.loc ?? []).filter((part) => part !== 'body').join('.');
          return field ? `${field}: ${issue.msg ?? ''}` : (issue.msg ?? '');
        })
        .join('; ');
    }
  } catch {
    // Odpowiedz bez tresci JSON - uzywamy statusu HTTP.
  }
  return `Blad ${response.status}: ${response.statusText}`;
}

function post<T>(path: string, body: unknown): Promise<T> {
  return request<T>(path, { method: 'POST', body: JSON.stringify(body) });
}

export const api = {
  scenarios: () => request<ScenarioSummary[]>('/scenarios'),
  tariffs: () => request<TariffSummary[]>('/tariffs'),
  strategies: () => request<StrategyView[]>('/strategies'),

  tariffCurve: (tariffId: string, day?: string) =>
    request<TariffCurve>(`/tariffs/${tariffId}/curve${day ? `?day=${day}` : ''}`),

  createSimulation: (payload: SimulationRequest) =>
    post<SimulationResponse>('/simulations', payload),

  listRuns: (limit = 25) => request<RunSummary[]>(`/simulations?limit=${limit}`),
  runReport: (runId: string) => request<RunReport>(`/simulations/${runId}`),
  runStatus: (runId: string) => request<LiveRunView>(`/simulations/${runId}/status`),
  runTimeseries: (runId: string) => request<TickSample[]>(`/simulations/${runId}/timeseries`),
  liveRuns: () => request<LiveRunView[]>('/simulations/live'),

  stopRun: (runId: string) => post<LiveRunView>(`/simulations/${runId}/stop`, {}),
  setSpeed: (runId: string, minutesPerSecond: number) =>
    post<LiveRunView>(`/simulations/${runId}/speed`, {
      minutes_per_second: minutesPerSecond,
    }),
  sendCommand: (runId: string, deviceId: string, action: string, payload: unknown = {}) =>
    post<void>(`/simulations/${runId}/commands`, {
      device_id: deviceId,
      action,
      payload,
    }),

  deleteRun: (runId: string) => request<void>(`/simulations/${runId}`, { method: 'DELETE' }),

  createComparison: (payload: ComparisonRequest) =>
    post<ComparisonReport>('/comparisons', payload),
  listComparisons: (limit = 25) =>
    request<ComparisonSummary[]>(`/comparisons?limit=${limit}`),
  comparison: (comparisonId: string) =>
    request<ComparisonReport>(`/comparisons/${comparisonId}`),

  catalogCategories: () => request<CategoryDescription[]>('/catalog/categories'),
  catalogDevices: () => request<CatalogDevice[]>('/catalog/devices'),
  createCatalogDevice: (payload: CatalogDeviceCreate) =>
    post<CatalogDevice>('/catalog/devices', payload),
  deleteCatalogDevice: (deviceId: string) =>
    request<void>(`/catalog/devices/${encodeURIComponent(deviceId)}`, { method: 'DELETE' }),

  buildings: () => request<BuildingView[]>('/buildings'),
  previewBuilding: (draft: BuildingDraft) => post<BuildingPreview>('/buildings/preview', draft),
  createBuilding: (draft: BuildingDraft) => post<ScenarioSummary>('/buildings', draft),
  deleteBuilding: (buildingId: string) =>
    request<void>(`/buildings/${encodeURIComponent(buildingId)}`, { method: 'DELETE' }),

  runExportUrl: (runId: string) => `${API_PREFIX}/simulations/${runId}/export`,
  comparisonExportUrl: (comparisonId: string) =>
    `${API_PREFIX}/comparisons/${comparisonId}/export`,
};

/** Adres kanalu telemetrii dla przebiegu na zywo. */
export function telemetryUrl(runId: string): string {
  const protocol = window.location.protocol === 'https:' ? 'wss' : 'ws';
  return `${protocol}://${window.location.host}/ws/simulations/${runId}`;
}
