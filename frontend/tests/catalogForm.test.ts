/**
 * Testy formularza urzadzenia katalogu: wartosci poczatkowe, walidacja zakresow
 * z opisu kategorii i skladanie tresci zapytania do API.
 */

import { describe, expect, it } from 'vitest';

import type { CategoryDescription, CategoryField } from '@/api/types';
import {
  buildDevicePayload,
  describeRange,
  deviceFormInput,
  initialValues,
  parseFieldValue,
} from '@/lib/catalogForm';

function field(overrides: Partial<CategoryField>): CategoryField {
  return {
    key: 'value',
    label: 'Wartosc',
    unit: '',
    source: 'karta katalogowa',
    kind: 'number',
    required: true,
    default: null,
    minimum: null,
    minimum_exclusive: false,
    maximum: null,
    maximum_exclusive: false,
    options: [],
    ...overrides,
  };
}

const TANK: CategoryDescription = {
  category: 'dhw_tank',
  label: 'Zasobnik CWU / podgrzewacz',
  document: 'karta produktu 812/2013',
  fields: [
    field({ key: 'volume_l', label: 'Pojemnosc', unit: 'l', minimum: 10, maximum: 2000 }),
    field({ key: 'standing_loss_w', label: 'Straty postojowe S', unit: 'W', minimum: 0 }),
    field({
      key: 'heater_kw',
      label: 'Moc grzalki',
      unit: 'kW',
      minimum: 0,
      minimum_exclusive: true,
      maximum: 20,
    }),
    field({
      key: 'heating',
      label: 'Rodzaj grzania',
      kind: 'choice',
      options: [
        { value: 'heat_pump', label: 'pompa ciepla' },
        { value: 'electric', label: 'grzalka elektryczna' },
      ],
    }),
    field({ key: 'cycles', label: 'Cykle', kind: 'integer', required: false, default: 3 }),
  ],
};

const VALID_INPUT = {
  name: '  Zasobnik testowy 200 l ',
  eprel: '123456',
  source: 'karta produktu',
  values: {
    volume_l: '200',
    standing_loss_w: '52,5',
    heater_kw: '3',
    heating: 'electric',
    cycles: '',
  },
};

describe('initialValues', () => {
  it('uses defaults and preselects the first option', () => {
    expect(initialValues(TANK)).toEqual({
      volume_l: '',
      standing_loss_w: '',
      heater_kw: '',
      heating: 'heat_pump',
      cycles: '3',
    });
  });
});

describe('parseFieldValue', () => {
  it('accepts a decimal comma', () => {
    expect(parseFieldValue(TANK.fields[1], '52,5')).toEqual({ value: 52.5, error: null });
  });

  it('honours exclusive bounds', () => {
    expect(parseFieldValue(TANK.fields[2], '0').error).toContain('> 0');
    expect(parseFieldValue(TANK.fields[2], '0.1').error).toBeNull();
    expect(parseFieldValue(TANK.fields[0], '2001').error).toContain('<= 2000');
  });

  it('rejects non-integers in integer fields and unknown options', () => {
    expect(parseFieldValue(TANK.fields[4], '2.5').error).toBe('Podaj liczbe calkowita');
    expect(parseFieldValue(TANK.fields[3], 'gaz').error).toBe('Wybierz jedna z opcji');
  });

  it('treats an empty optional field as missing, not as zero', () => {
    expect(parseFieldValue(TANK.fields[4], ' ')).toEqual({ value: null, error: null });
    expect(parseFieldValue(TANK.fields[0], '').error).toBe('Pole wymagane');
  });
});

describe('buildDevicePayload', () => {
  it('builds the API payload from valid input', () => {
    const { payload, errors } = buildDevicePayload(TANK, VALID_INPUT);

    expect(errors).toEqual({});
    expect(payload).toEqual({
      category: 'dhw_tank',
      name: 'Zasobnik testowy 200 l',
      eprel: '123456',
      source: 'karta produktu',
      values: { volume_l: 200, standing_loss_w: 52.5, heater_kw: 3, heating: 'electric' },
    });
  });

  it('reports errors per field and returns no payload', () => {
    const { payload, errors } = buildDevicePayload(TANK, {
      ...VALID_INPUT,
      name: ' ',
      eprel: 'EU-1',
      values: { ...VALID_INPUT.values, volume_l: '5', heater_kw: 'abc' },
    });

    expect(payload).toBeNull();
    expect(Object.keys(errors).sort()).toEqual(['eprel', 'heater_kw', 'name', 'volume_l']);
  });

  it('sends a missing EPREL number as null', () => {
    const { payload } = buildDevicePayload(TANK, { ...VALID_INPUT, eprel: '' });

    expect(payload?.eprel).toBeNull();
  });
});

describe('deviceFormInput', () => {
  it('fills the edit form with stored values and round-trips to the same payload', () => {
    const { payload } = buildDevicePayload(TANK, VALID_INPUT);
    const stored = {
      id: 'zasobnik-testowy-200-l',
      category: 'dhw_tank' as const,
      name: payload!.name,
      eprel: payload!.eprel ?? null,
      source: payload!.source,
      built_in: false,
      values: { ...payload!.values, cycles: null },
    };

    const input = deviceFormInput(TANK, stored);

    expect(input.values).toEqual({
      volume_l: '200',
      standing_loss_w: '52.5',
      heater_kw: '3',
      heating: 'electric',
      cycles: '',
    });
    expect(buildDevicePayload(TANK, input).payload).toEqual(payload);
  });
});

describe('describeRange', () => {
  it('describes both bounds', () => {
    expect(describeRange(TANK.fields[2])).toBe('> 0 i <= 20');
    expect(describeRange(field({}))).toBe('');
  });
});
