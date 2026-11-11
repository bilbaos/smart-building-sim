/**
 * Formularz urzadzenia katalogu budowany z opisu kategorii z backendu.
 *
 * Zakresy i wymagalnosc pol pochodza z ``GET /api/catalog/categories``, czyli z tych
 * samych modeli, ktore waliduja dane po stronie serwera. Walidacja tutaj sluzy tylko
 * temu, zeby uzytkownik zobaczyl blad przy polu, zanim formularz trafi do API.
 */

import type {
  CatalogDevice,
  CatalogDeviceCreate,
  CatalogValue,
  CategoryDescription,
  CategoryField,
} from '@/api/types';

export type FormValues = Record<string, string>;

export interface DeviceFormInput {
  name: string;
  eprel: string;
  source: string;
  values: FormValues;
}

export interface DeviceFormResult {
  payload: CatalogDeviceCreate | null;
  /** Bledy wedlug klucza pola; ``name`` i ``eprel`` dotycza pol wspolnych. */
  errors: Record<string, string>;
}

/** Wartosci poczatkowe: domyslne z opisu, a dla wyboru pierwsza opcja. */
export function initialValues(category: CategoryDescription): FormValues {
  const values: FormValues = {};
  for (const field of category.fields) {
    if (field.default !== null) {
      values[field.key] = String(field.default);
    } else if (field.kind === 'choice' && field.options.length > 0) {
      values[field.key] = String(field.options[0].value);
    } else {
      values[field.key] = '';
    }
  }
  return values;
}

/** Formularz edycji: wartosci zapisanego urzadzenia, a brakujace - domyslne. */
export function deviceFormInput(
  category: CategoryDescription,
  device: CatalogDevice,
): DeviceFormInput {
  const values = initialValues(category);
  for (const field of category.fields) {
    const value = device.values[field.key];
    if (value !== null && value !== undefined) {
      values[field.key] = String(value);
    } else if (!field.required) {
      values[field.key] = '';
    }
  }
  return { name: device.name, eprel: device.eprel ?? '', source: device.source, values };
}

/** Opis zakresu pola do podpowiedzi, np. "> 0 i <= 1000". */
export function describeRange(field: CategoryField): string {
  const parts: string[] = [];
  if (field.minimum !== null) {
    parts.push(`${field.minimum_exclusive ? '>' : '>='} ${field.minimum}`);
  }
  if (field.maximum !== null) {
    parts.push(`${field.maximum_exclusive ? '<' : '<='} ${field.maximum}`);
  }
  return parts.join(' i ');
}

export function parseFieldValue(
  field: CategoryField,
  raw: string,
): { value: CatalogValue; error: string | null } {
  const text = raw.trim();
  if (text === '') {
    return { value: null, error: field.required ? 'Pole wymagane' : null };
  }

  if (field.kind === 'choice') {
    const option = field.options.find((item) => String(item.value) === text);
    return option
      ? { value: option.value, error: null }
      : { value: null, error: 'Wybierz jedna z opcji' };
  }

  const value = Number(text.replace(',', '.'));
  if (!Number.isFinite(value)) {
    return { value: null, error: 'Podaj liczbe' };
  }
  if (field.kind === 'integer' && !Number.isInteger(value)) {
    return { value: null, error: 'Podaj liczbe calkowita' };
  }
  if (field.minimum !== null) {
    const below = field.minimum_exclusive ? value <= field.minimum : value < field.minimum;
    if (below) {
      return { value: null, error: `Dozwolony zakres: ${describeRange(field)}` };
    }
  }
  if (field.maximum !== null) {
    const above = field.maximum_exclusive ? value >= field.maximum : value > field.maximum;
    if (above) {
      return { value: null, error: `Dozwolony zakres: ${describeRange(field)}` };
    }
  }
  return { value, error: null };
}

/** Sprawdza formularz i sklada tresc ``POST /api/catalog/devices``. */
export function buildDevicePayload(
  category: CategoryDescription,
  input: DeviceFormInput,
): DeviceFormResult {
  const errors: Record<string, string> = {};
  const name = input.name.trim();
  if (!name) {
    errors.name = 'Podaj nazwe urzadzenia';
  }
  const eprel = input.eprel.trim();
  if (eprel && !/^[0-9]{1,12}$/.test(eprel)) {
    errors.eprel = 'Numer EPREL to same cyfry';
  }

  const values: Record<string, CatalogValue> = {};
  for (const field of category.fields) {
    const { value, error } = parseFieldValue(field, input.values[field.key] ?? '');
    if (error) {
      errors[field.key] = error;
    } else if (value !== null) {
      values[field.key] = value;
    }
  }

  if (Object.keys(errors).length > 0) {
    return { payload: null, errors };
  }
  return {
    payload: {
      category: category.category,
      name,
      eprel: eprel || null,
      source: input.source.trim(),
      values,
    },
    errors,
  };
}
