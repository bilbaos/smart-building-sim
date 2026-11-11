/**
 * Typy odwzorowujace kontrakt API backendu.
 *
 * Nazwy pol sa celowo identyczne z modelami Pydantic - dzieki temu odpowiedzi
 * serwera trafiaja do komponentow bez warstwy tlumaczacej, a rozjazd kontraktu
 * ujawnia sie od razu w kompilacji TypeScriptu.
 */

export type Zone = 'night' | 'day_offpeak' | 'day_peak';

// ---------------------------------------------------------------------------
// Konta i sesje
// ---------------------------------------------------------------------------

export type Role = 'guest' | 'user' | 'admin';

/** Biezaca sesja; ``csrf_token`` trzeba odsylac w naglowku ``X-CSRF-Token``. */
export interface Me {
  role: Role;
  login: string | null;
  user_id: number | null;
  csrf_token: string;
}

export interface Credentials {
  login: string;
  password: string;
}

export interface UserSummary {
  id: number;
  login: string;
  role: string;
  created_at: string;
  devices: number;
  configurations: number;
  runs: number;
  comparisons: number;
}

export interface UserDeletionSummary {
  login: string;
  private_devices: number;
  kept_global_devices: number;
  configurations: number;
  runs: number;
  comparisons: number;
}

export type ExportFormat = 'csv' | 'json';

/**
 * Cykl zycia urzadzenia: prywatne (widzi je autor) -> zgloszone do zatwierdzenia ->
 * globalne (widza wszyscy) albo odrzucone z uzasadnieniem; administrator moze
 * cofnac zatwierdzenie (globalne -> prywatne autora).
 */
export type DeviceStatus = 'private' | 'pending' | 'approved' | 'rejected';

export type AdminDeviceAction = 'approve' | 'reject' | 'revoke';

export interface TariffVersionSummary {
  tariff_id: string;
  version: number;
  valid_from: string;
  note: string;
  created_at: string;
  created_by: string | null;
}

/** Dane wejsciowe zapisanego przebiegu - takze wersja cennika, z ktora go policzono. */
export interface RunInputs {
  run_id: string;
  configuration_snapshot: Record<string, unknown> | null;
  parameters: Record<string, unknown>;
  tariff_id: string;
  tariff_version: number;
  tariff_definition: TariffDefinition;
}

// ---------------------------------------------------------------------------
// Definicja taryfy (format plikow data/tariffs/*.json)
// ---------------------------------------------------------------------------

export interface FixedFees {
  network_fixed_monthly: number;
  subscription_monthly: number;
  trade_monthly: number;
}

export interface ZoneRate {
  energy: number;
  distribution: number;
}

export interface PriceSet {
  label: string;
  rates: Partial<Record<Zone, ZoneRate>>;
}

export interface ScheduleRule {
  months: number[];
  days: 'workday' | 'holiday' | 'all';
  price_set: string;
  hours: Partial<Record<Zone, string[]>>;
}

export interface TariffDefinition {
  id: string;
  name: string;
  description: string;
  valid_from: string | null;
  sources: string[];
  currency: string;
  prices_include_vat: boolean;
  co2_intensity_kg_per_kwh: number;
  feed_in_price_pln_per_kwh: number;
  fixed_fees: FixedFees;
  zones: Partial<Record<Zone, string>>;
  price_sets: Record<string, PriceSet>;
  schedule: ScheduleRule[];
}

export type DeviceCategory =
  | 'shiftable'
  | 'charger'
  | 'thermal'
  | 'environmental'
  | 'baseload'
  | 'generation'
  | 'storage';

export type DeviceState =
  | 'off'
  | 'idle'
  | 'pending'
  | 'scheduled'
  | 'running'
  | 'charging'
  | 'discharging'
  | 'heating'
  | 'cooling'
  | 'generating'
  | 'done';

export type SimulationMode = 'batch' | 'live';

export interface DeviceSnapshot {
  id: string;
  name: string;
  category: DeviceCategory;
  room: string;
  icon: string;
  state: DeviceState;
  power_kw: number;
  energy_kwh: number;
  detail: Record<string, unknown>;
  scheduled_start: string | null;
  deadline: string | null;
  progress: number | null;
}

export interface TickSample {
  timestamp: string;
  load_kw: number;
  generation_kw: number;
  storage_kw: number;
  grid_import_kw: number;
  grid_export_kw: number;
  price_energy: number;
  price_distribution: number;
  price_total: number;
  zone: Zone;
  step_cost_pln: number;
  cumulative_cost_pln: number;
  cumulative_import_kwh: number;
  cumulative_export_kwh: number;
  indoor_temp_c: number;
  outdoor_temp_c: number;
  dhw_temp_c: number;
  irradiance_w_m2: number;
  occupants_home: number;
  device_power_kw: Record<string, number>;
}

export interface PricePoint {
  start: string;
  hour: number;
  energy: number;
  distribution: number;
  zone: Zone;
  season: 'winter' | 'summer';
  day_type: 'workday' | 'holiday';
  total: number;
  zone_label: string;
}

export interface TariffCurve {
  tariff_id: string;
  tariff_name: string;
  day: string;
  season: 'winter' | 'summer';
  day_type: 'workday' | 'holiday';
  points: PricePoint[];
  min_total: number;
  max_total: number;
  average_total: number;
}

export interface TariffSummary {
  id: string;
  name: string;
  description: string;
  currency: string;
  prices_include_vat: boolean;
  co2_intensity_kg_per_kwh: number;
  feed_in_price_pln_per_kwh: number;
  fixed_fees_monthly_pln: number;
  /** Strefy wystepujace w taryfie z nazwami nadanymi przez sprzedawce. */
  zone_labels: Partial<Record<Zone, string>>;
  /** Obowiazujaca (najnowsza) wersja cennika. */
  version?: number | null;
  valid_from?: string | null;
}

export interface ScenarioSummary {
  id: string;
  name: string;
  description: string;
  location: string;
  floor_area_m2: number;
  residents: number;
  grid_limit_kw: number;
  comfort_min_c: number;
  comfort_max_c: number;
  device_count: number;
  shiftable_ids: string[];
  charger_ids: string[];
  has_heat_pump: boolean;
  has_pv: boolean;
  has_battery: boolean;
  /** Budynek utworzony w kreatorze (a nie wbudowany). */
  custom: boolean;
}

// ---------------------------------------------------------------------------
// Katalog urzadzen i kreator budynku
// ---------------------------------------------------------------------------

/** Kategoria urzadzenia katalogu (rozni sie od kategorii urzadzen w symulacji). */
export type CatalogCategory =
  | 'washing_machine'
  | 'tumble_dryer'
  | 'dishwasher'
  | 'refrigerator'
  | 'lighting'
  | 'heat_pump'
  | 'dhw_tank'
  | 'air_conditioner'
  | 'wallbox'
  | 'electric_vehicle'
  | 'pv_module'
  | 'battery'
  | 'robot_vacuum'
  | 'smart_plugs';

export type CatalogValue = number | string | null;

export interface CategoryOption {
  value: string | number;
  label: string;
}

export interface CategoryField {
  key: string;
  label: string;
  unit: string;
  source: string;
  kind: 'number' | 'integer' | 'choice';
  required: boolean;
  default: number | string | null;
  minimum: number | null;
  minimum_exclusive: boolean;
  maximum: number | null;
  maximum_exclusive: boolean;
  options: CategoryOption[];
}

export interface CategoryDescription {
  category: CatalogCategory;
  label: string;
  document: string;
  fields: CategoryField[];
}

export interface CatalogDevice {
  id: string;
  category: CatalogCategory;
  name: string;
  eprel: string | null;
  source: string;
  /** Urzadzenie globalne (zatwierdzone) - tylko do odczytu dla uzytkownikow. */
  built_in: boolean;
  values: Record<string, CatalogValue>;
  status?: DeviceStatus;
  /** Czy wywolujacy moze zmienic lub usunac urzadzenie. */
  editable?: boolean;
  review_note?: string;
  /** Wlasciciel i autor - tylko w widoku administratora. */
  owner_login?: string | null;
  author_login?: string | null;
  updated_at?: string | null;
}

export interface CatalogDeviceCreate {
  category: CatalogCategory;
  name: string;
  id?: string;
  eprel?: string | null;
  source: string;
  values: Record<string, CatalogValue>;
}

export type CatalogDeviceUpdate = Omit<CatalogDeviceCreate, 'category' | 'id'>;

export type BuildingKind = 'house' | 'apartment';
export type InsulationStandard = 'old' | 'medium' | 'new';

export interface BuildingSettings {
  washing_runs_per_week: number | null;
  dishwasher_runs_per_week: number | null;
  vacuum_runs_per_week: number | null;
  lighting_sources: number | null;
  pv_modules: number | null;
  pv_tilt_deg: number;
  pv_azimuth_deg: number;
  ev_daily_km: number;
}

export interface BuildingDraft {
  id?: string | null;
  name: string;
  description: string;
  kind: BuildingKind;
  floor_area_m2: number;
  insulation: InsulationStandard;
  residents: number;
  grid_limit_kw: number | null;
  devices: Partial<Record<CatalogCategory, string>>;
  settings: BuildingSettings;
}

export interface BuildingSpec extends BuildingDraft {
  id: string;
}

export interface BuildingView {
  spec: BuildingSpec;
  custom: boolean;
}

export interface PreviewParameter {
  group: string;
  label: string;
  value: number | string;
  unit: string;
}

export interface BuildingPreview {
  summary: ScenarioSummary;
  parameters: PreviewParameter[];
}

export interface StrategyView {
  id: string;
  name: string;
  description: string;
  optimizing: boolean;
}

export interface ComfortMetrics {
  indoor_below_band_minutes: number;
  indoor_above_band_minutes: number;
  max_indoor_deviation_k: number;
  dhw_below_comfort_minutes: number;
  dhw_unmet_draw_minutes: number;
  dhw_draw_minutes: number;
  appliance_deadline_misses: number;
  appliance_late_minutes: number;
  charge_deadline_misses: number;
  unmet_charge_energy_kwh: number;
  completed_appliance_cycles: number;
  completed_charge_sessions: number;
  /** Zadania otwarte w chwili zamkniecia horyzontu - efekt brzegowy okna symulacji. */
  unfinished_appliance_cycles: number;
  pending_charge_energy_kwh: number;
  total_discomfort_minutes: number;
  hard_constraint_violations: number;
  dhw_unmet_draw_ratio: number;
  is_acceptable: boolean;
}

export interface CostBreakdown {
  energy_pln: number;
  distribution_pln: number;
  fixed_pln: number;
  export_revenue_pln: number;
  variable_pln: number;
  total_pln: number;
}

export interface EnergySummary {
  import_kwh: number;
  export_kwh: number;
  consumption_kwh: number;
  generation_kwh: number;
  self_consumption_kwh: number;
  self_sufficiency_ratio: number;
}

export interface ZoneShare {
  zone: Zone;
  label: string;
  energy_kwh: number;
  share: number;
}

export interface DeviceEnergyShare {
  id: string;
  name: string;
  category: string;
  energy_kwh: number;
  share: number;
}

export interface Projection {
  daily_pln: number;
  monthly_pln: number;
  annual_pln: number;
}

export interface RunReport {
  run_id: string;
  label: string;
  strategy: string;
  scenario_id: string;
  tariff_id: string;
  tariff_name: string;
  start: string;
  end: string;
  days: number;
  seed: number;
  weather_source: string;
  /** `open-meteo` - planer uzywal prognoz archiwalnych, `perfect` - pogody rzeczywistej. */
  forecast_source: string;
  /** Pasmo komfortu przebiegu; `null` w raportach zapisanych przed wprowadzeniem pola. */
  comfort_min_c?: number | null;
  comfort_max_c?: number | null;
  energy: EnergySummary;
  cost: CostBreakdown;
  weighted_average_price_pln_per_kwh: number;
  weighted_average_energy_price_pln_per_kwh: number;
  zones: ZoneShare[];
  low_price_zone_share: number;
  peak_grid_import_kw: number;
  grid_limit_exceedance_steps: number;
  curtailed_energy_kwh: number;
  load_management_steps: number;
  co2_kg: number;
  comfort: ComfortMetrics;
  devices: DeviceEnergyShare[];
  projection: Projection;
  dispatched_appliance_requests: number;
  dispatched_charge_requests: number;
}

export interface ComparisonSavings {
  cost_saving_pln: number;
  cost_saving_percent: number;
  variable_saving_pln: number;
  variable_saving_percent: number;
  price_reduction_pln_per_kwh: number;
  price_reduction_percent: number;
  energy_delta_kwh: number;
  energy_delta_percent: number;
  peak_delta_kw: number;
  co2_saving_kg: number;
  low_price_zone_share_delta: number;
  monthly_saving_pln: number;
  annual_saving_pln: number;
}

export interface ComparisonReport {
  comparison_id: string;
  scenario_id: string;
  tariff_id: string;
  tariff_name: string;
  start: string;
  days: number;
  seed: number;
  baseline: RunReport;
  optimized: RunReport;
  savings: ComparisonSavings;
  comparable: boolean;
  notes: string[];
}

export interface ComparisonSummary {
  id: string;
  created_at: string;
  scenario_id: string;
  tariff_id: string;
  start: string;
  days: number;
  seed: number;
  baseline_strategy: string;
  optimized_strategy: string;
  cost_saving_pln: number;
  cost_saving_percent: number;
  price_reduction_pln_per_kwh: number;
  annual_saving_pln: number;
  comparable: boolean;
  tariff_version?: number | null;
  /** Wlasciciel - tylko w widoku administratora. */
  owner_login?: string | null;
}

export interface RunSummary {
  id: string;
  created_at: string;
  scenario_id: string;
  tariff_id: string;
  strategy: string;
  label: string;
  start: string;
  days: number;
  seed: number;
  mode: string;
  weather_source: string;
  import_kwh: number;
  total_cost_pln: number;
  weighted_average_price_pln_per_kwh: number;
  peak_grid_import_kw: number;
  co2_kg: number;
  comfort_acceptable: boolean;
  /** Numer wersji cennika uzytej w przebiegu. */
  tariff_version?: number | null;
  duration_ms?: number | null;
  owner_login?: string | null;
}

export interface SimulationResponse {
  run_id: string;
  mode: SimulationMode;
  status: string;
  websocket_url: string | null;
  report: RunReport | null;
}

export interface LiveRunView {
  run_id: string;
  status: string;
  progress: number;
  current_time: string;
  start: string;
  end: string;
  scenario_id: string;
  tariff_id: string;
  strategy: string;
  speed_minutes_per_second: number;
  comfort_min_c?: number | null;
  comfort_max_c?: number | null;
  error: string | null;
  last_sample: TickSample | null;
  report: RunReport | null;
}

/** Pasmo komfortu wybrane przed przebiegiem; brak obu granic - pasmo budynku. */
export interface ComfortBandOverride {
  comfort_min_c?: number | null;
  comfort_max_c?: number | null;
}

export interface SimulationRequest extends ComfortBandOverride {
  scenario_id: string;
  /** Brak - taryfa domyslna backendu (TAURON G13s). */
  tariff_id?: string;
  strategy: string;
  start?: string | null;
  days: number;
  seed: number;
  mode: SimulationMode;
  step_minutes?: number;
  speed_minutes_per_second?: number;
  horizon_hours?: number;
  timeseries_resolution_minutes?: number;
  label?: string;
}

export interface ComparisonRequest extends ComfortBandOverride {
  scenario_id: string;
  tariff_id?: string;
  start?: string | null;
  days: number;
  seed: number;
  step_minutes?: number;
  horizon_hours?: number;
  timeseries_resolution_minutes?: number;
  baseline_strategy?: string;
  optimized_strategy?: string;
}

/** Ramka telemetrii przysylana przez WebSocket po kazdym kroku symulacji. */
export interface TelemetryFrame {
  type: 'hello' | 'tick' | 'ack' | 'error' | 'pong';
  run_id?: string;
  status?: string;
  progress?: number;
  sample?: TickSample;
  devices?: DeviceSnapshot[];
  message?: string;
  start?: string;
  end?: string;
  scenario_id?: string;
  tariff_id?: string;
  strategy?: string;
}
