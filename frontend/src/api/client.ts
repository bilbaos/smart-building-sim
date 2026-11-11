/**
 * Klient HTTP backendu.
 *
 * Wszystkie adresy sa wzgledne - w trybie deweloperskim obsluguje je proxy Vite,
 * a w kontenerze serwer statyczny. Bledy HTTP sa zamieniane na ``ApiError`` z
 * czytelnym komunikatem, ktory interfejs moze pokazac uzytkownikowi wprost.
 *
 * Sesja zyje w ciasteczku httpOnly ustawianym przez backend - skrypt go nie widzi.
 * Operacje zmieniajace stan wysylaja dodatkowo token CSRF z ``/api/auth/me``
 * w naglowku ``X-CSRF-Token``; obca strona nie zna tokenu, wiec nie podrobi zadania.
 */

import type {
  AdminDeviceAction,
  BuildingDraft,
  BuildingPreview,
  BuildingView,
  CatalogDevice,
  CatalogDeviceCreate,
  CatalogDeviceUpdate,
  CategoryDescription,
  ComparisonReport,
  ComparisonRequest,
  ComparisonSummary,
  Credentials,
  DeviceStatus,
  ExportFormat,
  LiveRunView,
  Me,
  RunInputs,
  RunReport,
  RunSummary,
  ScenarioSummary,
  SimulationRequest,
  SimulationResponse,
  StrategyView,
  TariffCurve,
  TariffDefinition,
  TariffSummary,
  TariffVersionSummary,
  TickSample,
  UserDeletionSummary,
  UserSummary,
} from './types';

const API_PREFIX = '/api';
export const CSRF_HEADER = 'X-CSRF-Token';
const UNSAFE_METHODS = new Set(['POST', 'PUT', 'PATCH', 'DELETE']);

let csrfToken: string | null = null;
let unauthorizedHandler: (() => void) | null = null;

/** Token CSRF biezacej sesji; ``null`` po wylogowaniu. */
export function setCsrfToken(token: string | null): void {
  csrfToken = token;
}

/** Wywolywane, gdy serwer odpowie 401 - sesja wygasla albo zostala uniewazniona. */
export function onUnauthorized(handler: (() => void) | null): void {
  unauthorizedHandler = handler;
}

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
  const method = (init?.method ?? 'GET').toUpperCase();
  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
    ...((init?.headers as Record<string, string> | undefined) ?? {}),
  };
  if (UNSAFE_METHODS.has(method)) {
    // Zadania zakladajace sesje (logowanie, gosc) nie maja jeszcze tokenu - backend
    // wymaga wtedy samej obecnosci naglowka, ktorego obca strona nie ustawi.
    headers[CSRF_HEADER] = csrfToken ?? 'nowa-sesja';
  }
  const response = await fetch(`${API_PREFIX}${path}`, {
    ...init,
    method,
    headers,
    credentials: 'same-origin',
  });

  if (!response.ok) {
    const message = await readError(response);
    if (response.status === 401 && !path.startsWith('/auth/')) {
      unauthorizedHandler?.();
    }
    throw new ApiError(message, response.status);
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

function put<T>(path: string, body: unknown): Promise<T> {
  return request<T>(path, { method: 'PUT', body: JSON.stringify(body) });
}

function remove(path: string): Promise<void> {
  return request<void>(path, { method: 'DELETE' });
}

const id = encodeURIComponent;

export const api = {
  me: () => request<Me>('/auth/me'),
  login: (credentials: Credentials) => post<Me>('/auth/login', credentials),
  register: (credentials: Credentials) => post<Me>('/auth/register', credentials),
  continueAsGuest: () => post<Me>('/auth/guest', {}),
  logout: () => post<void>('/auth/logout', {}),

  scenarios: () => request<ScenarioSummary[]>('/scenarios'),
  tariffs: () => request<TariffSummary[]>('/tariffs'),
  strategies: () => request<StrategyView[]>('/strategies'),

  tariffCurve: (tariffId: string, day?: string) =>
    request<TariffCurve>(`/tariffs/${tariffId}/curve${day ? `?day=${day}` : ''}`),
  tariffDefinition: (tariffId: string) => request<TariffDefinition>(`/tariffs/${id(tariffId)}`),
  tariffVersions: (tariffId: string) =>
    request<TariffVersionSummary[]>(`/tariffs/${id(tariffId)}/versions`),

  createSimulation: (payload: SimulationRequest) =>
    post<SimulationResponse>('/simulations', payload),

  listRuns: (limit = 25) => request<RunSummary[]>(`/simulations?limit=${limit}`),
  runReport: (runId: string) => request<RunReport>(`/simulations/${runId}`),
  runInputs: (runId: string) => request<RunInputs>(`/simulations/${runId}/inputs`),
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

  deleteRun: (runId: string) => remove(`/simulations/${runId}`),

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
  updateCatalogDevice: (deviceId: string, payload: CatalogDeviceUpdate) =>
    put<CatalogDevice>(`/catalog/devices/${id(deviceId)}`, payload),
  submitCatalogDevice: (deviceId: string) =>
    post<CatalogDevice>(`/catalog/devices/${id(deviceId)}/submit`, {}),
  withdrawCatalogDevice: (deviceId: string) =>
    post<CatalogDevice>(`/catalog/devices/${id(deviceId)}/withdraw`, {}),
  deleteCatalogDevice: (deviceId: string) => remove(`/catalog/devices/${id(deviceId)}`),

  buildings: () => request<BuildingView[]>('/buildings'),
  previewBuilding: (draft: BuildingDraft) => post<BuildingPreview>('/buildings/preview', draft),
  createBuilding: (draft: BuildingDraft) => post<ScenarioSummary>('/buildings', draft),
  updateBuilding: (buildingId: string, draft: BuildingDraft) =>
    put<ScenarioSummary>(`/buildings/${id(buildingId)}`, draft),
  deleteBuilding: (buildingId: string) => remove(`/buildings/${id(buildingId)}`),

  adminDevices: (status?: DeviceStatus) =>
    request<CatalogDevice[]>(`/admin/devices${status ? `?status=${status}` : ''}`),
  reviewDevice: (deviceId: string, action: AdminDeviceAction, note = '') =>
    post<CatalogDevice>(`/admin/devices/${id(deviceId)}/${action}`, { note }),
  publishTariffVersion: (tariffId: string, definition: TariffDefinition, note: string) =>
    post<TariffVersionSummary>(`/admin/tariffs/${id(tariffId)}/versions`, { definition, note }),
  adminUsers: () => request<UserSummary[]>('/admin/users'),
  deleteUser: (userId: number) =>
    request<UserDeletionSummary>(`/admin/users/${userId}`, { method: 'DELETE' }),
  adminRuns: (limit = 200) => request<RunSummary[]>(`/admin/runs?limit=${limit}`),
  adminComparisons: (limit = 200) =>
    request<ComparisonSummary[]>(`/admin/comparisons?limit=${limit}`),

  runExportUrl: (runId: string, format: ExportFormat = 'csv') =>
    `${API_PREFIX}/simulations/${runId}/export?format=${format}`,
  comparisonExportUrl: (comparisonId: string, format: ExportFormat = 'csv') =>
    `${API_PREFIX}/comparisons/${comparisonId}/export?format=${format}`,
};

/** Adres kanalu telemetrii dla przebiegu na zywo. */
export function telemetryUrl(runId: string): string {
  const protocol = window.location.protocol === 'https:' ? 'wss' : 'ws';
  return `${protocol}://${window.location.host}/ws/simulations/${runId}`;
}
