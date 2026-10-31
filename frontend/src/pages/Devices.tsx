/**
 * Katalog urzadzen.
 *
 * Kazde urzadzenie jest opisane wylacznie danymi z etykiety UE, karty produktu albo
 * karty katalogowej. Formularz dodawania powstaje z opisu kategorii z backendu, wiec
 * nowe pole w modelu kategorii pojawia sie tu bez zmian w kodzie interfejsu.
 */

import { useMemo, useState } from 'react';

import { api } from '@/api/client';
import type {
  CatalogCategory,
  CatalogDevice,
  CatalogValue,
  CategoryDescription,
  CategoryField,
} from '@/api/types';
import { Badge, Card, EmptyState, ErrorBanner, Loader } from '@/components/ui';
import { useAction, useResource } from '@/hooks/useAsync';
import {
  buildDevicePayload,
  describeRange,
  initialValues,
  type FormValues,
} from '@/lib/catalogForm';

function formatValue(field: CategoryField, value: CatalogValue | undefined): string {
  if (value === null || value === undefined) {
    return '-';
  }
  const option = field.options.find((item) => item.value === value);
  if (option) {
    return option.label;
  }
  const text = typeof value === 'number' ? value.toLocaleString('pl-PL') : value;
  return field.unit ? `${text} ${field.unit}` : text;
}

function DeviceRow({
  device,
  category,
  onDelete,
  deleting,
}: {
  device: CatalogDevice;
  category: CategoryDescription;
  onDelete: (device: CatalogDevice) => void;
  deleting: boolean;
}) {
  return (
    <li className="rounded-lg border border-slate-800 bg-slate-900/40 p-3">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <p className="text-sm font-medium text-slate-100">{device.name}</p>
          <p className="mt-0.5 font-mono text-xs text-slate-500">{device.id}</p>
        </div>
        <div className="flex items-center gap-2">
          {device.built_in ? (
            <Badge>wbudowane</Badge>
          ) : (
            <Badge className="bg-sky-500/15 text-sky-300">wlasne</Badge>
          )}
          {device.eprel && (
            <a
              className="badge bg-emerald-500/10 text-emerald-300 hover:bg-emerald-500/20"
              href={`https://eprel.ec.europa.eu/qr/${device.eprel}`}
              target="_blank"
              rel="noreferrer"
            >
              EPREL {device.eprel}
            </a>
          )}
          {!device.built_in && (
            <button
              type="button"
              className="btn-ghost px-2 py-1 text-xs text-rose-300"
              disabled={deleting}
              onClick={() => onDelete(device)}
            >
              Usun
            </button>
          )}
        </div>
      </div>
      <dl className="mt-2 grid gap-x-4 gap-y-1 text-xs sm:grid-cols-2">
        {category.fields.map((field) => (
          <div key={field.key} className="flex justify-between gap-3">
            <dt className="text-slate-400">{field.label}</dt>
            <dd className="font-mono text-slate-200">
              {formatValue(field, device.values[field.key])}
            </dd>
          </div>
        ))}
      </dl>
      {device.source && <p className="mt-2 text-xs text-slate-500">Zrodlo: {device.source}</p>}
    </li>
  );
}

function AddDeviceForm({
  categories,
  onCreated,
}: {
  categories: CategoryDescription[];
  onCreated: () => void;
}) {
  const [categoryKey, setCategoryKey] = useState<CatalogCategory>(categories[0].category);
  const category = categories.find((item) => item.category === categoryKey) ?? categories[0];
  const [name, setName] = useState('');
  const [eprel, setEprel] = useState('');
  const [source, setSource] = useState('');
  const [values, setValues] = useState<FormValues>(() => initialValues(category));
  const [errors, setErrors] = useState<Record<string, string>>({});

  const create = useAction(api.createCatalogDevice);

  const changeCategory = (key: CatalogCategory) => {
    const next = categories.find((item) => item.category === key) ?? categories[0];
    setCategoryKey(next.category);
    setValues(initialValues(next));
    setErrors({});
    create.reset();
  };

  const submit = async () => {
    const result = buildDevicePayload(category, { name, eprel, source, values });
    setErrors(result.errors);
    if (!result.payload) {
      return;
    }
    const created = await create.run(result.payload);
    if (created) {
      setName('');
      setEprel('');
      setSource('');
      setValues(initialValues(category));
      onCreated();
    }
  };

  return (
    <Card title="Dodaj urzadzenie">
      <form
        className="space-y-4"
        onSubmit={(event) => {
          event.preventDefault();
          void submit();
        }}
      >
        <label className="block">
          <span className="field-label">Kategoria</span>
          <select
            className="field-input"
            value={categoryKey}
            onChange={(event) => changeCategory(event.target.value as CatalogCategory)}
          >
            {categories.map((item) => (
              <option key={item.category} value={item.category}>
                {item.label}
              </option>
            ))}
          </select>
          <span className="mt-1 block text-xs text-slate-500">Dane z: {category.document}</span>
        </label>

        <label className="block">
          <span className="field-label">Nazwa (producent i model)</span>
          <input
            className="field-input"
            value={name}
            onChange={(event) => setName(event.target.value)}
          />
          {errors.name && <span className="mt-1 block text-xs text-rose-300">{errors.name}</span>}
        </label>

        <div className="grid gap-4 sm:grid-cols-2">
          <label className="block">
            <span className="field-label">Numer EPREL (opcjonalnie)</span>
            <input
              className="field-input"
              inputMode="numeric"
              value={eprel}
              onChange={(event) => setEprel(event.target.value)}
            />
            {errors.eprel && (
              <span className="mt-1 block text-xs text-rose-300">{errors.eprel}</span>
            )}
          </label>
          <label className="block">
            <span className="field-label">Dokument zrodlowy</span>
            <input
              className="field-input"
              placeholder="np. karta produktu, nr dokumentu"
              value={source}
              onChange={(event) => setSource(event.target.value)}
            />
          </label>
        </div>

        <div className="grid gap-4 sm:grid-cols-2">
          {category.fields.map((field) => (
            <label key={field.key} className="block">
              <span className="field-label">
                {field.label}
                {field.unit && ` [${field.unit}]`}
                {!field.required && ' (opcjonalnie)'}
              </span>
              {field.kind === 'choice' ? (
                <select
                  className="field-input"
                  value={values[field.key] ?? ''}
                  onChange={(event) =>
                    setValues({ ...values, [field.key]: event.target.value })
                  }
                >
                  {field.options.map((option) => (
                    <option key={String(option.value)} value={String(option.value)}>
                      {option.label}
                    </option>
                  ))}
                </select>
              ) : (
                <input
                  className="field-input"
                  inputMode="decimal"
                  value={values[field.key] ?? ''}
                  onChange={(event) =>
                    setValues({ ...values, [field.key]: event.target.value })
                  }
                />
              )}
              <span className="mt-1 block text-xs text-slate-500">
                {field.source}
                {describeRange(field) && `, zakres ${describeRange(field)}`}
              </span>
              {errors[field.key] && (
                <span className="mt-1 block text-xs text-rose-300">{errors[field.key]}</span>
              )}
            </label>
          ))}
        </div>

        <button type="submit" className="btn-primary" disabled={create.pending}>
          {create.pending ? 'Zapisuje...' : 'Dodaj do katalogu'}
        </button>
        {create.error && <ErrorBanner message={create.error} />}
      </form>
    </Card>
  );
}

export function Devices() {
  const data = useResource(
    () => Promise.all([api.catalogCategories(), api.catalogDevices()]),
    [],
  );
  const remove = useAction(api.deleteCatalogDevice);

  const categories = useMemo(() => data.data?.[0] ?? [], [data.data]);
  const devices = useMemo(() => data.data?.[1] ?? [], [data.data]);

  const deleteDevice = async (device: CatalogDevice) => {
    if (!window.confirm(`Usunac urzadzenie "${device.name}" z katalogu?`)) {
      return;
    }
    remove.reset();
    await remove.run(device.id);
    data.reload();
  };

  if (data.loading) {
    return <Loader label="Wczytywanie katalogu urzadzen..." />;
  }
  if (data.error) {
    return <ErrorBanner message={data.error} onRetry={data.reload} />;
  }

  return (
    <div className="grid gap-6 xl:grid-cols-[minmax(0,1fr)_460px]">
      <div className="space-y-4">
        <p className="text-sm text-slate-400">
          Urzadzenia sa opisane tylko danymi z etykiet energetycznych UE, kart produktu i kart
          katalogowych. Wielkosci, ktorych dokumenty nie podaja, sa stalymi modelu opisanymi w
          dokumentacji.
        </p>
        {remove.error && <ErrorBanner message={remove.error} />}
        {categories.map((category) => {
          const items = devices.filter((device) => device.category === category.category);
          return (
            <Card key={category.category} title={category.label}>
              {items.length === 0 ? (
                <EmptyState
                  title="Brak urzadzen"
                  description="Dodaj model z karty produktu w formularzu obok."
                />
              ) : (
                <ul className="space-y-2">
                  {items.map((device) => (
                    <DeviceRow
                      key={device.id}
                      device={device}
                      category={category}
                      deleting={remove.pending}
                      onDelete={(item) => void deleteDevice(item)}
                    />
                  ))}
                </ul>
              )}
            </Card>
          );
        })}
      </div>
      {categories.length > 0 && (
        <div>
          <AddDeviceForm categories={categories} onCreated={data.reload} />
        </div>
      )}
    </div>
  );
}
