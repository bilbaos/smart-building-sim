/**
 * Stan i walidacja kreatora budynku.
 *
 * Reguly odpowiadaja ``app/catalog/composer.py``: dom wymaga pompy ciepla i zasobnika
 * CWU grzanego pompa, mieszkanie ma ogrzewanie miejskie i elektryczny podgrzewacz, a PV
 * i magazyn sa tylko w domu. Ostateczna walidacje robi backend - tutaj chodzi o to,
 * zeby blad pokazac w kroku, w ktorym da sie go poprawic.
 */

import type {
  BuildingDraft,
  BuildingKind,
  BuildingSettings,
  CatalogCategory,
  CatalogDevice,
  InsulationStandard,
} from '@/api/types';

export const KIND_LABELS: Record<BuildingKind, string> = {
  house: 'Dom jednorodzinny',
  apartment: 'Mieszkanie w bloku',
};

export const INSULATION_LABELS: Record<InsulationStandard, string> = {
  old: 'Stary (bez docieplenia)',
  medium: 'Sredni',
  new: 'Nowy (dobra izolacja)',
};

export const REQUIRED_CATEGORIES: Record<BuildingKind, CatalogCategory[]> = {
  house: ['heat_pump', 'dhw_tank'],
  apartment: ['dhw_tank'],
};

export const FORBIDDEN_CATEGORIES: Record<BuildingKind, CatalogCategory[]> = {
  house: [],
  apartment: ['heat_pump', 'pv_module', 'battery'],
};

const DHW_HEATING: Record<BuildingKind, string> = {
  house: 'heat_pump',
  apartment: 'electric',
};

export const DEFAULT_GRID_LIMIT_KW: Record<BuildingKind, number> = {
  house: 11,
  apartment: 7,
};

export const DEFAULT_LIGHTING_SOURCES: Record<BuildingKind, number> = {
  house: 25,
  apartment: 15,
};

export const DEFAULT_VACUUM_RUNS: Record<BuildingKind, number> = {
  house: 3,
  apartment: 2,
};

export const DEFAULT_SETTINGS: BuildingSettings = {
  washing_runs_per_week: null,
  dishwasher_runs_per_week: null,
  vacuum_runs_per_week: null,
  lighting_sources: null,
  pv_modules: null,
  pv_tilt_deg: 35,
  pv_azimuth_deg: 180,
  ev_daily_km: 37,
};

export function defaultDraft(kind: BuildingKind = 'house'): BuildingDraft {
  return {
    name: '',
    description: '',
    kind,
    floor_area_m2: kind === 'house' ? 140 : 62,
    insulation: 'medium',
    residents: kind === 'house' ? 3 : 2,
    grid_limit_kw: null,
    devices: {},
    settings: { ...DEFAULT_SETTINGS },
  };
}

/** Domyslna liczba cykli w tygodniu, gdy uzytkownik jej nie poda. */
export function defaultCycles(residents: number): { washing: number; dishwasher: number } {
  return { washing: 1 + residents, dishwasher: 2 + residents };
}

export function isRequired(kind: BuildingKind, category: CatalogCategory): boolean {
  return REQUIRED_CATEGORIES[kind].includes(category);
}

export function isAllowed(kind: BuildingKind, category: CatalogCategory): boolean {
  return !FORBIDDEN_CATEGORIES[kind].includes(category);
}

/** Urzadzenia, ktore mozna wybrac w danej kategorii (zasobnik CWU wg typu budynku). */
export function devicesFor(
  kind: BuildingKind,
  category: CatalogCategory,
  devices: CatalogDevice[],
): CatalogDevice[] {
  return devices.filter(
    (device) =>
      device.category === category &&
      (category !== 'dhw_tank' || device.values.heating === DHW_HEATING[kind]),
  );
}

/** Wybor urzadzenia; pusty ``deviceId`` usuwa kategorie z budynku. */
export function selectDevice(
  draft: BuildingDraft,
  category: CatalogCategory,
  deviceId: string,
): BuildingDraft {
  const devices = { ...draft.devices };
  if (deviceId) {
    devices[category] = deviceId;
  } else {
    delete devices[category];
  }
  return { ...draft, devices };
}

/** Zmiana typu usuwa urzadzenia niedozwolone w nowym typie i zly zasobnik CWU. */
export function changeKind(
  draft: BuildingDraft,
  kind: BuildingKind,
  devices: CatalogDevice[],
): BuildingDraft {
  let next: BuildingDraft = { ...draft, kind };
  for (const category of FORBIDDEN_CATEGORIES[kind]) {
    next = selectDevice(next, category, '');
  }
  const tankId = next.devices.dhw_tank;
  if (tankId && !devicesFor(kind, 'dhw_tank', devices).some((device) => device.id === tankId)) {
    next = selectDevice(next, 'dhw_tank', '');
  }
  return next;
}

function inRange(value: number | null, min: number, max: number): boolean {
  return value !== null && Number.isFinite(value) && value >= min && value <= max;
}

/** Krok 1: typ, metraz, standard, domownicy i przylacze. */
export function validateBasics(draft: BuildingDraft): string[] {
  const errors: string[] = [];
  if (!draft.name.trim()) {
    errors.push('Podaj nazwe budynku.');
  }
  if (!inRange(draft.floor_area_m2, 20, 1000)) {
    errors.push('Metraz musi lezec miedzy 20 a 1000 m2.');
  }
  if (!Number.isInteger(draft.residents) || !inRange(draft.residents, 1, 10)) {
    errors.push('Liczba domownikow to liczba calkowita od 1 do 10.');
  }
  if (draft.grid_limit_kw !== null && !inRange(draft.grid_limit_kw, 0.1, 100)) {
    errors.push('Moc przylacza musi lezec miedzy 0,1 a 100 kW.');
  }
  return errors;
}

/** Krok 2: wymagane i dozwolone urzadzenia oraz ich ustawienia. */
export function validateDevices(draft: BuildingDraft, catalog: CatalogDevice[]): string[] {
  const errors: string[] = [];
  const has = (category: CatalogCategory) => Boolean(draft.devices[category]);
  const kindLabel = draft.kind === 'house' ? 'Dom' : 'Mieszkanie';

  for (const category of REQUIRED_CATEGORIES[draft.kind]) {
    if (!has(category)) {
      errors.push(
        category === 'heat_pump'
          ? `${kindLabel} wymaga pompy ciepla.`
          : `${kindLabel} wymaga zasobnika lub podgrzewacza CWU.`,
      );
    }
  }
  for (const category of FORBIDDEN_CATEGORIES[draft.kind]) {
    if (has(category)) {
      errors.push(`${kindLabel} nie moze miec urzadzenia kategorii ${category}.`);
    }
  }
  for (const [category, deviceId] of Object.entries(draft.devices)) {
    if (!catalog.some((device) => device.id === deviceId && device.category === category)) {
      errors.push(`Urzadzenie ${deviceId} nie istnieje w katalogu.`);
    }
  }
  const tankId = draft.devices.dhw_tank;
  if (tankId && !devicesFor(draft.kind, 'dhw_tank', catalog).some((item) => item.id === tankId)) {
    errors.push(
      draft.kind === 'house'
        ? 'Dom wymaga zasobnika CWU grzanego pompa ciepla.'
        : 'Mieszkanie wymaga elektrycznego podgrzewacza CWU.',
    );
  }
  if (has('battery') && !has('pv_module')) {
    errors.push('Magazyn energii wymaga instalacji PV.');
  }
  if (has('wallbox') !== has('electric_vehicle')) {
    errors.push('Wallbox i samochod elektryczny wybiera sie razem.');
  }
  if (has('tumble_dryer') && !has('washing_machine')) {
    errors.push('Suszarka pracuje po pralce - wybierz tez pralke.');
  }

  const settings = draft.settings;
  if (has('pv_module')) {
    if (!Number.isInteger(settings.pv_modules) || !inRange(settings.pv_modules, 1, 100)) {
      errors.push('Podaj liczbe modulow PV (1-100).');
    }
    if (!inRange(settings.pv_tilt_deg, 0, 90)) {
      errors.push('Nachylenie modulow musi lezec miedzy 0 a 90 stopni.');
    }
    if (!inRange(settings.pv_azimuth_deg, 0, 359.9)) {
      errors.push('Azymut modulow musi lezec miedzy 0 a 360 stopni.');
    }
  }
  const cycles: [keyof BuildingSettings, string][] = [
    ['washing_runs_per_week', 'prania'],
    ['dishwasher_runs_per_week', 'zmywania'],
    ['vacuum_runs_per_week', 'sprzatania'],
  ];
  for (const [key, label] of cycles) {
    const value = settings[key];
    if (value !== null && !inRange(value, 0, 21)) {
      errors.push(`Liczba cykli ${label} w tygodniu musi lezec miedzy 0 a 21.`);
    }
  }
  if (
    settings.lighting_sources !== null &&
    (!Number.isInteger(settings.lighting_sources) || !inRange(settings.lighting_sources, 1, 200))
  ) {
    errors.push('Liczba zrodel swiatla to liczba calkowita od 1 do 200.');
  }
  if (has('electric_vehicle') && !inRange(settings.ev_daily_km, 0, 500)) {
    errors.push('Dzienny przebieg auta musi lezec miedzy 0 a 500 km.');
  }
  return errors;
}

/** Puste pole formularza oznacza wartosc domyslna (``null``). */
export function parseOptionalNumber(text: string): number | null {
  const trimmed = text.trim();
  if (!trimmed) {
    return null;
  }
  const value = Number(trimmed.replace(',', '.'));
  return Number.isFinite(value) ? value : Number.NaN;
}
