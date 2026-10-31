/**
 * Testy walidacji kreatora budynku. Reguly powinny odpowiadac backendowi
 * (``app/catalog/composer.py``), zeby blad pojawial sie w kroku, w ktorym da sie
 * go poprawic, a nie dopiero przy zapisie.
 */

import { describe, expect, it } from 'vitest';

import type { BuildingDraft, CatalogDevice } from '@/api/types';
import {
  changeKind,
  defaultCycles,
  defaultDraft,
  devicesFor,
  isAllowed,
  isRequired,
  parseOptionalNumber,
  selectDevice,
  validateBasics,
  validateDevices,
} from '@/lib/buildingWizard';

function device(
  id: string,
  category: CatalogDevice['category'],
  values: CatalogDevice['values'] = {},
): CatalogDevice {
  return { id, category, name: id, eprel: null, source: '', built_in: true, values };
}

const CATALOG: CatalogDevice[] = [
  device('tcap', 'heat_pump'),
  device('galmet', 'dhw_tank', { heating: 'heat_pump' }),
  device('boiler', 'dhw_tank', { heating: 'electric' }),
  device('washer', 'washing_machine'),
  device('dryer', 'tumble_dryer'),
  device('jinko', 'pv_module'),
  device('byd', 'battery'),
  device('zaptec', 'wallbox'),
  device('id3', 'electric_vehicle'),
];

function house(devices: BuildingDraft['devices'] = { heat_pump: 'tcap', dhw_tank: 'galmet' }) {
  return { ...defaultDraft('house'), name: 'Dom', devices };
}

describe('validateBasics', () => {
  it('accepts the default house with a name', () => {
    expect(validateBasics(house())).toEqual([]);
  });

  it('requires a name, a sane area, whole residents and a positive grid limit', () => {
    const errors = validateBasics({
      ...defaultDraft('house'),
      floor_area_m2: 10,
      residents: 2.5,
      grid_limit_kw: 0,
    });

    expect(errors).toHaveLength(4);
  });

  it('treats an empty grid limit as the default for the building type', () => {
    expect(validateBasics({ ...house(), grid_limit_kw: null })).toEqual([]);
  });
});

describe('validateDevices', () => {
  it('accepts a house with a heat pump and a heat-pump tank', () => {
    expect(validateDevices(house(), CATALOG)).toEqual([]);
  });

  it('requires a heat pump in a house', () => {
    const errors = validateDevices(house({ dhw_tank: 'galmet' }), CATALOG);

    expect(errors).toEqual(['Dom wymaga pompy ciepla.']);
  });

  it('rejects an electric heater in a house and PV in an apartment', () => {
    expect(validateDevices(house({ heat_pump: 'tcap', dhw_tank: 'boiler' }), CATALOG)).toEqual([
      'Dom wymaga zasobnika CWU grzanego pompa ciepla.',
    ]);
    const flat = {
      ...defaultDraft('apartment'),
      devices: { dhw_tank: 'boiler', pv_module: 'jinko' },
    };
    expect(validateDevices(flat, CATALOG)).toHaveLength(2);
  });

  it('checks device dependencies', () => {
    const errors = validateDevices(
      house({
        heat_pump: 'tcap',
        dhw_tank: 'galmet',
        battery: 'byd',
        wallbox: 'zaptec',
        tumble_dryer: 'dryer',
      }),
      CATALOG,
    );

    expect(errors).toEqual([
      'Magazyn energii wymaga instalacji PV.',
      'Wallbox i samochod elektryczny wybiera sie razem.',
      'Suszarka pracuje po pralce - wybierz tez pralke.',
    ]);
  });

  it('requires the module count once PV is selected', () => {
    const draft = house({ heat_pump: 'tcap', dhw_tank: 'galmet', pv_module: 'jinko' });

    expect(validateDevices(draft, CATALOG)).toEqual(['Podaj liczbe modulow PV (1-100).']);
    const withModules = { ...draft, settings: { ...draft.settings, pv_modules: 14 } };
    expect(validateDevices(withModules, CATALOG)).toEqual([]);
  });

  it('reports devices missing from the catalog', () => {
    const draft = house({ heat_pump: 'tcap', dhw_tank: 'galmet', lighting: 'x' });

    const errors = validateDevices(draft, CATALOG);

    expect(errors).toEqual(['Urzadzenie x nie istnieje w katalogu.']);
  });

  it('validates optional cycle counts only when given', () => {
    const draft = house();
    const invalid = { ...draft, settings: { ...draft.settings, washing_runs_per_week: 30 } };

    expect(validateDevices(invalid, CATALOG)).toHaveLength(1);
  });
});

describe('device selection', () => {
  it('removes the category when the empty option is chosen', () => {
    const draft = selectDevice(house(), 'heat_pump', '');

    expect(draft.devices).toEqual({ dhw_tank: 'galmet' });
  });

  it('changing the kind drops devices not allowed in an apartment', () => {
    const draft = changeKind(
      house({ heat_pump: 'tcap', dhw_tank: 'galmet', pv_module: 'jinko', washing_machine: 'washer' }),
      'apartment',
      CATALOG,
    );

    expect(draft.kind).toBe('apartment');
    expect(draft.devices).toEqual({ washing_machine: 'washer' });
  });

  it('offers only matching water heaters for the building type', () => {
    expect(devicesFor('house', 'dhw_tank', CATALOG).map((item) => item.id)).toEqual(['galmet']);
    expect(devicesFor('apartment', 'dhw_tank', CATALOG).map((item) => item.id)).toEqual(['boiler']);
  });

  it('marks required and forbidden categories per building type', () => {
    expect(isRequired('house', 'heat_pump')).toBe(true);
    expect(isRequired('apartment', 'heat_pump')).toBe(false);
    expect(isAllowed('apartment', 'battery')).toBe(false);
    expect(isAllowed('house', 'battery')).toBe(true);
  });
});

describe('helpers', () => {
  it('default cycles grow with residents', () => {
    expect(defaultCycles(3)).toEqual({ washing: 4, dishwasher: 5 });
  });

  it('parses optional numbers', () => {
    expect(parseOptionalNumber('')).toBeNull();
    expect(parseOptionalNumber('2,5')).toBe(2.5);
    expect(Number.isNaN(parseOptionalNumber('abc'))).toBe(true);
  });
});
