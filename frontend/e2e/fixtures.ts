/**
 * Atrapy odpowiedzi backendu dla testow E2E.
 *
 * Testy interfejsu sprawdzaja przeplyw uzytkownika, a nie fizyke symulacji, dlatego
 * odpowiedzi sa ustalone z gory. Dzieki temu przypadki sa szybkie i powtarzalne, a
 * poprawnosc samych wynikow weryfikuja testy backendu.
 */

import type { Page } from '@playwright/test';

const REPORT_BASE = {
  scenario_id: 'default',
  tariff_id: 'tauron_g13s',
  tariff_name: 'TAURON Tanie Godziny (G13s)',
  start: '2025-01-12T00:00:00',
  end: '2025-01-19T00:00:00',
  days: 7,
  seed: 0,
  weather_source: 'open-meteo',
  forecast_source: 'open-meteo',
  zones: [
    { zone: 'night', label: 'Nocna', energy_kwh: 90, share: 0.6 },
    { zone: 'day_peak', label: 'Dzienna szczytowa', energy_kwh: 60, share: 0.4 },
  ],
  low_price_zone_share: 0.6,
  grid_limit_exceedance_steps: 0,
  curtailed_energy_kwh: 0,
  load_management_steps: 0,
  devices: [
    { id: 'heat_pump', name: 'Pompa ciepla', category: 'thermal', energy_kwh: 80, share: 0.53 },
    { id: 'ev_charger', name: 'Wallbox', category: 'charger', energy_kwh: 40, share: 0.27 },
  ],
  dispatched_appliance_requests: 12,
  dispatched_charge_requests: 4,
};

const COMFORT_OK = {
  indoor_below_band_minutes: 0,
  indoor_above_band_minutes: 0,
  max_indoor_deviation_k: 0.2,
  dhw_below_comfort_minutes: 0,
  dhw_unmet_draw_minutes: 0,
  dhw_draw_minutes: 420,
  appliance_deadline_misses: 0,
  appliance_late_minutes: 0,
  charge_deadline_misses: 0,
  unmet_charge_energy_kwh: 0,
  completed_appliance_cycles: 12,
  completed_charge_sessions: 4,
  unfinished_appliance_cycles: 0,
  pending_charge_energy_kwh: 0,
  total_discomfort_minutes: 0,
  hard_constraint_violations: 0,
  dhw_unmet_draw_ratio: 0,
  is_acceptable: true,
};

function report(runId: string, label: string, strategy: string, totalPln: number) {
  return {
    ...REPORT_BASE,
    run_id: runId,
    label,
    strategy,
    energy: { import_kwh: 150, export_kwh: 0, consumption_kwh: 150, generation_kwh: 0 },
    cost: {
      energy_pln: totalPln * 0.6,
      distribution_pln: totalPln * 0.3,
      fixed_pln: totalPln * 0.1,
      export_revenue_pln: 0,
      variable_pln: totalPln * 0.9,
      total_pln: totalPln,
    },
    weighted_average_price_pln_per_kwh: totalPln / 150,
    weighted_average_energy_price_pln_per_kwh: (totalPln * 0.6) / 150,
    peak_grid_import_kw: 6.4,
    co2_kg: 105,
    comfort: COMFORT_OK,
    projection: { daily_pln: totalPln / 7, monthly_pln: totalPln * 4.35, annual_pln: totalPln * 52 },
  };
}

const BASELINE = report('run-baseline', 'Bez optymalizacji', 'naive', 140);
const OPTIMIZED = report('run-optimized', 'Z optymalizacja', 'price_aware_rule', 119);

const COMPARISON = {
  comparison_id: 'cmp-1',
  scenario_id: 'default',
  tariff_id: 'tauron_g13s',
  tariff_name: 'TAURON Tanie Godziny (G13s)',
  start: '2025-01-12T00:00:00',
  days: 7,
  seed: 0,
  baseline: BASELINE,
  optimized: OPTIMIZED,
  savings: {
    cost_saving_pln: 21,
    cost_saving_percent: 15,
    variable_saving_pln: 21,
    variable_saving_percent: 16.7,
    price_reduction_pln_per_kwh: 0.14,
    price_reduction_percent: 15,
    energy_delta_kwh: 0,
    energy_delta_percent: 0,
    peak_delta_kw: 0.4,
    co2_saving_kg: 0,
    low_price_zone_share_delta: 0.22,
    monthly_saving_pln: 91.3,
    annual_saving_pln: 1095,
  },
  comparable: true,
  notes: [],
};

const CURVE = {
  tariff_id: 'tauron_g13s',
  tariff_name: 'TAURON Tanie Godziny (G13s)',
  day: '2025-01-12',
  season: 'winter',
  day_type: 'workday',
  points: Array.from({ length: 24 }, (_, hour) => {
    const peak = hour >= 7 && hour < 13;
    return {
      start: `2025-01-12T${String(hour).padStart(2, '0')}:00:00`,
      hour,
      energy: peak ? 0.75 : 0.45,
      distribution: peak ? 0.35 : 0.12,
      zone: peak ? 'day_peak' : 'night',
      season: 'winter',
      day_type: 'workday',
      total: peak ? 1.1 : 0.57,
      zone_label: peak ? 'Dzienna szczytowa' : 'Nocna',
    };
  }),
  min_total: 0.57,
  max_total: 1.1,
  average_total: 0.7,
};

const TIMESERIES = (scale: number) =>
  Array.from({ length: 48 }, (_, index) => ({
    timestamp: new Date(Date.UTC(2025, 0, 12, index)).toISOString(),
    load_kw: 1.5,
    generation_kw: 0,
    storage_kw: 0,
    grid_import_kw: 1.5,
    grid_export_kw: 0,
    price_energy: 0.45,
    price_distribution: 0.12,
    price_total: 0.57,
    zone: 'night',
    step_cost_pln: 0.5 * scale,
    cumulative_cost_pln: 0.5 * scale * index,
    cumulative_import_kwh: 1.5 * index,
    cumulative_export_kwh: 0,
    indoor_temp_c: 21,
    outdoor_temp_c: 1,
    dhw_temp_c: 50,
    irradiance_w_m2: 0,
    occupants_home: 2,
    device_power_kw: {},
  }));

export interface StubSession {
  role: 'guest' | 'user' | 'admin';
  login: string | null;
  user_id: number | null;
  csrf_token: string;
}

export const USER_SESSION: StubSession = {
  role: 'user',
  login: 'jan',
  user_id: 2,
  csrf_token: 'csrf-test',
};

export const ADMIN_SESSION: StubSession = {
  role: 'admin',
  login: 'admin',
  user_id: 1,
  csrf_token: 'csrf-admin',
};

const GUEST_SESSION: StubSession = {
  role: 'guest',
  login: null,
  user_id: null,
  csrf_token: 'csrf-guest',
};

/**
 * Podstawia caly katalog i wyniki, ktore interfejs pobiera z backendu.
 *
 * ``session`` to sesja zwracana przez ``/api/auth/me``; ``null`` - brak ciasteczka
 * (ekran logowania), a "Kontynuuj jako gosc" zaklada sesje goscia.
 */
export async function stubBackend(
  page: Page,
  session: StubSession | null = USER_SESSION,
): Promise<void> {
  const json = async (
    route: Parameters<Parameters<Page['route']>[1]>[0],
    body: unknown,
    status = 200,
  ) => {
    await route.fulfill({
      status,
      contentType: 'application/json',
      body: JSON.stringify(body),
    });
  };

  let current = session;
  await page.route('**/api/auth/me', (route) =>
    current ? json(route, current) : json(route, { detail: 'Zaloguj sie' }, 401),
  );
  await page.route('**/api/auth/guest', (route) => {
    current = GUEST_SESSION;
    return json(route, GUEST_SESSION, 201);
  });
  await page.route('**/api/auth/logout', (route) => {
    current = null;
    return route.fulfill({ status: 204 });
  });

  await page.route('**/api/scenarios', (route) =>
    json(route, [
      {
        id: 'default',
        name: 'Dom jednorodzinny (odniesienie)',
        description: 'Budynek odniesienia z pompa ciepla i wallboxem.',
        location: 'Wroclaw',
        floor_area_m2: 140,
        residents: 4,
        grid_limit_kw: 11,
        comfort_min_c: 20,
        comfort_max_c: 24,
        device_count: 12,
        shiftable_ids: ['washing_machine', 'dishwasher'],
        charger_ids: ['ev_charger'],
        has_heat_pump: true,
        has_pv: false,
        has_battery: false,
        custom: false,
      },
    ]),
  );

  await page.route('**/api/tariffs', (route) =>
    json(route, [
      {
        id: 'tauron_g13s',
        name: 'TAURON Tanie Godziny (G13s)',
        description: 'Taryfa trzystrefowa z tania strefa nocna.',
        currency: 'PLN',
        prices_include_vat: true,
        co2_intensity_kg_per_kwh: 0.7,
        feed_in_price_pln_per_kwh: 0.3,
        fixed_fees_monthly_pln: 45,
        zone_labels: {
          night: 'nocna',
          day_offpeak: 'dzienna pozaszczytowa',
          day_peak: 'dzienna szczytowa',
        },
      },
      {
        id: 'energa_g12r',
        name: 'Energa G12r (Ekonomiczna Dolina)',
        description: 'Taryfa dwustrefowa z tania strefa 22-7 i 13-16.',
        currency: 'PLN',
        prices_include_vat: true,
        co2_intensity_kg_per_kwh: 0.65,
        feed_in_price_pln_per_kwh: 0.35,
        fixed_fees_monthly_pln: 30.52,
        zone_labels: { day_offpeak: 'pozaszczytowa', day_peak: 'szczytowa' },
      },
    ]),
  );

  await page.route('**/api/strategies', (route) =>
    json(route, [
      {
        id: 'naive',
        name: 'Bez optymalizacji',
        description: 'Urzadzenia startuja natychmiast.',
        optimizing: false,
      },
      {
        id: 'price_aware_rule',
        name: 'Regulowa, swiadoma taryfy',
        description: 'Przesuwanie obciazen do tanich stref.',
        optimizing: true,
      },
    ]),
  );

  // Adresy z parametrami zapytania dopasowujemy wyrazeniem regularnym - wzorce glob
  // Playwrighta nie obejmuja czesci po znaku zapytania.
  await page.route(/\/api\/tariffs\/[^/]+\/curve/, (route) => json(route, CURVE));
  await page.route(/\/api\/comparisons(\?.*)?$/, (route) =>
    route.request().method() === 'POST' ? json(route, COMPARISON) : json(route, [summary()]),
  );
  await page.route(/\/api\/comparisons\/cmp-1$/, (route) => json(route, COMPARISON));
  await page.route(/\/api\/simulations\/run-baseline\/timeseries/, (route) =>
    json(route, TIMESERIES(1)),
  );
  await page.route(/\/api\/simulations\/run-optimized\/timeseries/, (route) =>
    json(route, TIMESERIES(0.85)),
  );
}

function summary() {
  return {
    id: 'cmp-1',
    created_at: '2025-01-19T10:00:00',
    scenario_id: 'default',
    tariff_id: 'tauron_g13s',
    start: '2025-01-12T00:00:00',
    days: 7,
    seed: 0,
    baseline_strategy: 'naive',
    optimized_strategy: 'price_aware_rule',
    cost_saving_pln: 21,
    cost_saving_percent: 15,
    price_reduction_pln_per_kwh: 0.14,
    annual_saving_pln: 1095,
    comparable: true,
  };
}
