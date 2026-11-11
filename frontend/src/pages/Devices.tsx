/**
 * Katalog urzadzen.
 *
 * Kazde urzadzenie jest opisane wylacznie danymi z etykiety UE, karty produktu albo
 * karty katalogowej. Formularz dodawania powstaje z opisu kategorii z backendu, wiec
 * nowe pole w modelu kategorii pojawia sie tu bez zmian w kodzie interfejsu.
 *
 * Widoczne sa urzadzenia globalne i wlasne. Nowe urzadzenie uzytkownika jest
 * prywatne; mozna je zglosic do zatwierdzenia, a po akceptacji administratora staje
 * sie globalne. Urzadzenie administratora jest globalne od razu. Urzadzenia goscia
 * zyja tylko w jego sesji.
 */

import { useMemo, useState } from 'react';

import { api } from '@/api/client';
import type {
  CatalogCategory,
  CatalogDevice,
  CatalogDeviceCreate,
  CatalogValue,
  CategoryDescription,
  CategoryField,
  Role,
} from '@/api/types';
import { Badge, Card, EmptyState, ErrorBanner, Loader } from '@/components/ui';
import { useAction, useResource } from '@/hooks/useAsync';
import {
  DEVICE_STATUS_CLASSES,
  DEVICE_STATUS_LABELS,
  deviceActions,
  deviceStatus,
} from '@/lib/access';
import {
  buildDevicePayload,
  describeRange,
  deviceFormInput,
  initialValues,
  type FormValues,
} from '@/lib/catalogForm';
import { useAuthStore } from '@/store/useAuthStore';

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

type RowAction = 'edit' | 'delete' | 'submit' | 'withdraw';

function DeviceRow({
  device,
  category,
  role,
  busy,
  onAction,
}: {
  device: CatalogDevice;
  category: CategoryDescription;
  role: Role;
  busy: boolean;
  onAction: (device: CatalogDevice, action: RowAction) => void;
}) {
  const status = deviceStatus(device);
  const actions = deviceActions(device, role);
  return (
    <li className="rounded-lg border border-slate-800 bg-slate-900/40 p-3">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <p className="text-sm font-medium text-slate-100">{device.name}</p>
          <p className="mt-0.5 font-mono text-xs text-slate-500">{device.id}</p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Badge className={DEVICE_STATUS_CLASSES[status]}>
            {device.built_in ? 'globalne' : DEVICE_STATUS_LABELS[status]}
          </Badge>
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
          {actions.submit && (
            <button
              type="button"
              className="btn-ghost px-2 py-1 text-xs text-sky-300"
              disabled={busy}
              onClick={() => onAction(device, 'submit')}
            >
              Zglos jako globalne
            </button>
          )}
          {actions.withdraw && (
            <button
              type="button"
              className="btn-ghost px-2 py-1 text-xs"
              disabled={busy}
              onClick={() => onAction(device, 'withdraw')}
            >
              Wycofaj zgloszenie
            </button>
          )}
          {actions.edit && (
            <button
              type="button"
              className="btn-ghost px-2 py-1 text-xs"
              disabled={busy}
              onClick={() => onAction(device, 'edit')}
            >
              Edytuj
            </button>
          )}
          {actions.remove && (
            <button
              type="button"
              className="btn-ghost px-2 py-1 text-xs text-rose-300"
              disabled={busy}
              onClick={() => onAction(device, 'delete')}
            >
              Usun
            </button>
          )}
        </div>
      </div>
      {status === 'rejected' && device.review_note && (
        <p className="mt-2 text-xs text-rose-300">Powod odrzucenia: {device.review_note}</p>
      )}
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

function DeviceForm({
  categories,
  editing,
  role,
  onSaved,
  onCancel,
}: {
  categories: CategoryDescription[];
  /** Edytowane urzadzenie; brak - formularz dodawania. */
  editing: CatalogDevice | null;
  role: Role;
  onSaved: () => void;
  onCancel: () => void;
}) {
  const startCategory =
    categories.find((item) => item.category === editing?.category) ?? categories[0];
  const start = editing ? deviceFormInput(startCategory, editing) : null;

  const [categoryKey, setCategoryKey] = useState<CatalogCategory>(startCategory.category);
  const category = categories.find((item) => item.category === categoryKey) ?? categories[0];
  const [name, setName] = useState(start?.name ?? '');
  const [eprel, setEprel] = useState(start?.eprel ?? '');
  const [source, setSource] = useState(start?.source ?? '');
  const [values, setValues] = useState<FormValues>(
    () => start?.values ?? initialValues(category),
  );
  const [errors, setErrors] = useState<Record<string, string>>({});

  const save = useAction((payload: CatalogDeviceCreate) =>
    editing
      ? api.updateCatalogDevice(editing.id, {
          name: payload.name,
          eprel: payload.eprel,
          source: payload.source,
          values: payload.values,
        })
      : api.createCatalogDevice(payload),
  );

  const changeCategory = (key: CatalogCategory) => {
    const next = categories.find((item) => item.category === key) ?? categories[0];
    setCategoryKey(next.category);
    setValues(initialValues(next));
    setErrors({});
    save.reset();
  };

  const submit = async () => {
    const result = buildDevicePayload(category, { name, eprel, source, values });
    setErrors(result.errors);
    if (!result.payload) {
      return;
    }
    const saved = await save.run(result.payload);
    if (saved) {
      if (!editing) {
        setName('');
        setEprel('');
        setSource('');
        setValues(initialValues(category));
      }
      onSaved();
    }
  };

  const hint =
    role === 'admin'
      ? 'Urzadzenie administratora jest od razu globalne - widza je wszyscy.'
      : role === 'guest'
        ? 'Urzadzenie goscia istnieje tylko w tej sesji i nie trafia do bazy.'
        : 'Nowe urzadzenie jest prywatne. Mozesz je pozniej zglosic do zatwierdzenia jako globalne.';

  return (
    <Card
      title={editing ? `Edycja: ${editing.name}` : 'Dodaj urzadzenie'}
      action={
        editing && (
          <button type="button" className="btn-ghost text-xs" onClick={onCancel}>
            Anuluj edycje
          </button>
        )
      }
    >
      <form
        className="space-y-4"
        onSubmit={(event) => {
          event.preventDefault();
          void submit();
        }}
      >
        <p className="text-xs text-slate-500">
          {editing && !editing.built_in
            ? 'Po zmianie parametrow zgloszenie do zatwierdzenia trzeba ponowic.'
            : hint}
        </p>
        <label className="block">
          <span className="field-label">Kategoria</span>
          <select
            className="field-input"
            value={categoryKey}
            disabled={Boolean(editing)}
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

        <button type="submit" className="btn-primary" disabled={save.pending}>
          {save.pending ? 'Zapisuje...' : editing ? 'Zapisz zmiany' : 'Dodaj do katalogu'}
        </button>
        {save.error && <ErrorBanner message={save.error} />}
      </form>
    </Card>
  );
}

export function Devices() {
  const role = useAuthStore((state) => state.me?.role ?? 'guest');
  const data = useResource(
    () => Promise.all([api.catalogCategories(), api.catalogDevices()]),
    [],
  );
  const [editing, setEditing] = useState<CatalogDevice | null>(null);

  const change = useAction(async (device: CatalogDevice, action: RowAction) => {
    if (action === 'delete') {
      await api.deleteCatalogDevice(device.id);
    } else if (action === 'submit') {
      await api.submitCatalogDevice(device.id);
    } else if (action === 'withdraw') {
      await api.withdrawCatalogDevice(device.id);
    }
    return true;
  });

  const categories = useMemo(() => data.data?.[0] ?? [], [data.data]);
  const devices = useMemo(() => data.data?.[1] ?? [], [data.data]);

  const onAction = async (device: CatalogDevice, action: RowAction) => {
    if (action === 'edit') {
      setEditing(device);
      window.scrollTo({ top: 0, behavior: 'smooth' });
      return;
    }
    const question = `Usunac urzadzenie "${device.name}" z katalogu?`;
    if (action === 'delete' && !window.confirm(question)) {
      return;
    }
    change.reset();
    await change.run(device, action);
    if (editing?.id === device.id) {
      setEditing(null);
    }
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
          dokumentacji. Widzisz urzadzenia globalne oraz wlasne.
        </p>
        {change.error && <ErrorBanner message={change.error} />}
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
                      role={role}
                      busy={change.pending}
                      onAction={(item, action) => void onAction(item, action)}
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
          <DeviceForm
            key={editing?.id ?? 'new'}
            categories={categories}
            editing={editing}
            role={role}
            onSaved={() => {
              setEditing(null);
              data.reload();
            }}
            onCancel={() => setEditing(null)}
          />
        </div>
      )}
    </div>
  );
}
