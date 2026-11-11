/**
 * Moje budynki: kreator w trzech krokach i lista zapisanych budynkow.
 *
 * Uzytkownik podaje to, co zna - typ, metraz, standard izolacji, liczbe domownikow i
 * urzadzenia z katalogu. Wielkosci cieplne, obciazenie bytowe i harmonogram zgloszen
 * wylicza backend; krok 3 pokazuje je przed zapisem. Zapisany budynek jest od razu
 * dostepny w konfiguratorze jak budynki wbudowane.
 */

import { useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';

import { api } from '@/api/client';
import type {
  BuildingDraft,
  BuildingKind,
  BuildingSettings,
  BuildingView,
  CatalogCategory,
  CatalogDevice,
  CategoryDescription,
  InsulationStandard,
  PreviewParameter,
} from '@/api/types';
import { Badge, Card, EmptyState, ErrorBanner, Loader } from '@/components/ui';
import { useAction, useResource } from '@/hooks/useAsync';
import {
  DEFAULT_GRID_LIMIT_KW,
  DEFAULT_LIGHTING_SOURCES,
  DEFAULT_VACUUM_RUNS,
  INSULATION_LABELS,
  KIND_LABELS,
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
import { useAuthStore } from '@/store/useAuthStore';

type Step = 1 | 2 | 3;

const STEPS: { step: Step; label: string }[] = [
  { step: 1, label: 'Budynek' },
  { step: 2, label: 'Urzadzenia' },
  { step: 3, label: 'Podglad i zapis' },
];

function NumberInput({
  label,
  value,
  onChange,
  placeholder,
  hint,
}: {
  label: string;
  value: number | null;
  onChange: (value: number | null) => void;
  placeholder?: string;
  hint?: string;
}) {
  return (
    <label className="block">
      <span className="field-label">{label}</span>
      <input
        className="field-input"
        inputMode="decimal"
        placeholder={placeholder}
        value={value === null || Number.isNaN(value) ? '' : String(value)}
        onChange={(event) => onChange(parseOptionalNumber(event.target.value))}
      />
      {hint && <span className="mt-1 block text-xs text-slate-500">{hint}</span>}
    </label>
  );
}

function ErrorList({ errors }: { errors: string[] }) {
  if (errors.length === 0) {
    return null;
  }
  return <ErrorBanner message={errors.join(' ')} />;
}

function StepBasics({
  draft,
  devices,
  onChange,
}: {
  draft: BuildingDraft;
  devices: CatalogDevice[];
  onChange: (draft: BuildingDraft) => void;
}) {
  return (
    <div className="space-y-4">
      <div className="grid gap-4 sm:grid-cols-2">
        <label className="block">
          <span className="field-label">Nazwa budynku</span>
          <input
            className="field-input"
            value={draft.name}
            onChange={(event) => onChange({ ...draft, name: event.target.value })}
          />
        </label>
        <div>
          <span className="field-label">Typ</span>
          <div className="flex gap-1.5">
            {(Object.keys(KIND_LABELS) as BuildingKind[]).map((kind) => (
              <button
                key={kind}
                type="button"
                onClick={() => onChange(changeKind(draft, kind, devices))}
                className={`rounded-lg px-3 py-1.5 text-sm transition-colors ${
                  draft.kind === kind
                    ? 'bg-sky-500/20 text-sky-200'
                    : 'bg-slate-800 text-slate-300 hover:bg-slate-700'
                }`}
              >
                {KIND_LABELS[kind]}
              </button>
            ))}
          </div>
        </div>
      </div>

      <label className="block">
        <span className="field-label">Opis (opcjonalnie)</span>
        <textarea
          className="field-input"
          rows={2}
          value={draft.description}
          onChange={(event) => onChange({ ...draft, description: event.target.value })}
        />
      </label>

      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <NumberInput
          label="Metraz [m2]"
          value={draft.floor_area_m2}
          onChange={(value) => onChange({ ...draft, floor_area_m2: value ?? Number.NaN })}
        />
        <label className="block">
          <span className="field-label">Standard izolacji</span>
          <select
            className="field-input"
            value={draft.insulation}
            onChange={(event) =>
              onChange({ ...draft, insulation: event.target.value as InsulationStandard })
            }
          >
            {(Object.keys(INSULATION_LABELS) as InsulationStandard[]).map((standard) => (
              <option key={standard} value={standard}>
                {INSULATION_LABELS[standard]}
              </option>
            ))}
          </select>
        </label>
        <NumberInput
          label="Domownicy"
          value={draft.residents}
          onChange={(value) => onChange({ ...draft, residents: value ?? Number.NaN })}
        />
        <NumberInput
          label="Moc przylacza [kW]"
          value={draft.grid_limit_kw}
          placeholder={String(DEFAULT_GRID_LIMIT_KW[draft.kind])}
          hint={`puste = ${DEFAULT_GRID_LIMIT_KW[draft.kind]} kW`}
          onChange={(value) => onChange({ ...draft, grid_limit_kw: value })}
        />
      </div>
      <p className="text-xs text-slate-500">
        {draft.kind === 'house'
          ? 'Dom jest ogrzewany pompa ciepla, ktora grzeje tez zasobnik CWU. Mozna dodac PV i magazyn energii.'
          : 'Mieszkanie ma ogrzewanie miejskie (moc grzejnikow wynika ze strat ciepla) i elektryczny podgrzewacz CWU.'}
      </p>
    </div>
  );
}

function StepDevices({
  draft,
  categories,
  devices,
  onChange,
}: {
  draft: BuildingDraft;
  categories: CategoryDescription[];
  devices: CatalogDevice[];
  onChange: (draft: BuildingDraft) => void;
}) {
  const settings = draft.settings;
  const setSettings = (patch: Partial<BuildingSettings>) =>
    onChange({ ...draft, settings: { ...settings, ...patch } });
  const has = (category: CatalogCategory) => Boolean(draft.devices[category]);
  const cycles = defaultCycles(Number.isFinite(draft.residents) ? draft.residents : 1);

  return (
    <div className="space-y-4">
      <div className="grid gap-4 sm:grid-cols-2">
        {categories
          .filter((category) => isAllowed(draft.kind, category.category))
          .map((category) => {
            const options = devicesFor(draft.kind, category.category, devices);
            const required = isRequired(draft.kind, category.category);
            return (
              <label key={category.category} className="block">
                <span className="field-label">
                  {category.label}
                  {required && <span className="ml-1 text-amber-300">(wymagane)</span>}
                </span>
                <select
                  className="field-input"
                  value={draft.devices[category.category] ?? ''}
                  onChange={(event) =>
                    onChange(selectDevice(draft, category.category, event.target.value))
                  }
                >
                  <option value="">{required ? '- wybierz -' : '- brak -'}</option>
                  {options.map((device) => (
                    <option key={device.id} value={device.id}>
                      {device.name}
                      {device.built_in ? '' : ' (wlasne)'}
                    </option>
                  ))}
                </select>
              </label>
            );
          })}
      </div>

      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
        {has('washing_machine') && (
          <NumberInput
            label="Prania w tygodniu"
            value={settings.washing_runs_per_week}
            placeholder={String(cycles.washing)}
            hint="puste = 1 + liczba domownikow"
            onChange={(value) => setSettings({ washing_runs_per_week: value })}
          />
        )}
        {has('dishwasher') && (
          <NumberInput
            label="Zmywania w tygodniu"
            value={settings.dishwasher_runs_per_week}
            placeholder={String(cycles.dishwasher)}
            hint="puste = 2 + liczba domownikow"
            onChange={(value) => setSettings({ dishwasher_runs_per_week: value })}
          />
        )}
        {has('robot_vacuum') && (
          <NumberInput
            label="Sprzatania w tygodniu"
            value={settings.vacuum_runs_per_week}
            placeholder={String(DEFAULT_VACUUM_RUNS[draft.kind])}
            onChange={(value) => setSettings({ vacuum_runs_per_week: value })}
          />
        )}
        {has('lighting') && (
          <NumberInput
            label="Liczba zrodel swiatla"
            value={settings.lighting_sources}
            placeholder={String(DEFAULT_LIGHTING_SOURCES[draft.kind])}
            onChange={(value) => setSettings({ lighting_sources: value })}
          />
        )}
        {has('electric_vehicle') && (
          <NumberInput
            label="Dzienny przebieg auta [km]"
            value={settings.ev_daily_km}
            hint="domyslnie 37 km (GUS)"
            onChange={(value) => setSettings({ ev_daily_km: value ?? 37 })}
          />
        )}
        {has('pv_module') && (
          <>
            <NumberInput
              label="Liczba modulow PV"
              value={settings.pv_modules}
              onChange={(value) => setSettings({ pv_modules: value })}
            />
            <NumberInput
              label="Nachylenie modulow [st.]"
              value={settings.pv_tilt_deg}
              onChange={(value) => setSettings({ pv_tilt_deg: value ?? 35 })}
            />
            <NumberInput
              label="Azymut modulow [st.]"
              value={settings.pv_azimuth_deg}
              hint="180 = poludnie"
              onChange={(value) => setSettings({ pv_azimuth_deg: value ?? 180 })}
            />
          </>
        )}
      </div>
    </div>
  );
}

function PreviewTable({ parameters }: { parameters: PreviewParameter[] }) {
  const groups = useMemo(() => {
    const result = new Map<string, PreviewParameter[]>();
    for (const parameter of parameters) {
      result.set(parameter.group, [...(result.get(parameter.group) ?? []), parameter]);
    }
    return [...result.entries()];
  }, [parameters]);

  return (
    <div className="grid gap-4 lg:grid-cols-2">
      {groups.map(([group, items]) => (
        <div key={group}>
          <p className="card-title mb-2">{group}</p>
          <dl className="space-y-1 text-sm">
            {items.map((item) => (
              <div key={`${item.group}-${item.label}`} className="flex justify-between gap-4">
                <dt className="text-slate-400">{item.label}</dt>
                <dd className="whitespace-nowrap font-mono text-slate-200">
                  {typeof item.value === 'number'
                    ? item.value.toLocaleString('pl-PL')
                    : item.value}
                  {item.unit && ` ${item.unit}`}
                </dd>
              </div>
            ))}
          </dl>
        </div>
      ))}
    </div>
  );
}

function BuildingList({
  buildings,
  onTemplate,
  onEdit,
  onChanged,
}: {
  buildings: BuildingView[];
  onTemplate: (draft: BuildingDraft) => void;
  onEdit: (view: BuildingView) => void;
  onChanged: () => void;
}) {
  const navigate = useNavigate();
  const remove = useAction(api.deleteBuilding);

  const deleteBuilding = async (view: BuildingView) => {
    if (!window.confirm(`Usunac budynek "${view.spec.name}"?`)) {
      return;
    }
    remove.reset();
    await remove.run(view.spec.id);
    onChanged();
  };

  return (
    <Card title="Budynki">
      {remove.error && (
        <div className="mb-3">
          <ErrorBanner message={remove.error} />
        </div>
      )}
      {buildings.length === 0 ? (
        <EmptyState title="Brak budynkow" description="Utworz pierwszy budynek w kreatorze." />
      ) : (
        <ul className="space-y-2">
          {buildings.map((view) => (
            <li
              key={view.spec.id}
              className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-800 bg-slate-900/40 p-3"
            >
              <div>
                <p className="text-sm font-medium text-slate-100">
                  {view.spec.name}{' '}
                  {view.custom ? (
                    <Badge className="bg-sky-500/15 text-sky-300">wlasny</Badge>
                  ) : (
                    <Badge>domyslny</Badge>
                  )}
                </p>
                <p className="text-xs text-slate-500">
                  {KIND_LABELS[view.spec.kind]}, {view.spec.floor_area_m2} m2,{' '}
                  {view.spec.residents} os., standard{' '}
                  {INSULATION_LABELS[view.spec.insulation].toLowerCase()}
                </p>
              </div>
              <div className="flex gap-1">
                <button
                  type="button"
                  className="btn-ghost px-2 py-1 text-xs"
                  onClick={() => navigate(`/?scenario=${encodeURIComponent(view.spec.id)}`)}
                >
                  Symuluj
                </button>
                <button
                  type="button"
                  className="btn-ghost px-2 py-1 text-xs"
                  onClick={() =>
                    onTemplate({ ...view.spec, id: null, name: `${view.spec.name} (kopia)` })
                  }
                >
                  Uzyj jako szablonu
                </button>
                {view.custom && (
                  <button
                    type="button"
                    className="btn-ghost px-2 py-1 text-xs"
                    onClick={() => onEdit(view)}
                  >
                    Edytuj
                  </button>
                )}
                {view.custom && (
                  <button
                    type="button"
                    className="btn-ghost px-2 py-1 text-xs text-rose-300"
                    disabled={remove.pending}
                    onClick={() => void deleteBuilding(view)}
                  >
                    Usun
                  </button>
                )}
              </div>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

export function Buildings() {
  const navigate = useNavigate();
  const data = useResource(
    () => Promise.all([api.catalogCategories(), api.catalogDevices(), api.buildings()]),
    [],
  );
  const role = useAuthStore((state) => state.me?.role ?? 'guest');
  const [draft, setDraft] = useState<BuildingDraft>(() => defaultDraft());
  // Identyfikator edytowanego wlasnego budynku; null - nowy budynek.
  const [editingId, setEditingId] = useState<string | null>(null);
  const [step, setStep] = useState<Step>(1);
  const [errors, setErrors] = useState<string[]>([]);

  const preview = useAction(api.previewBuilding);
  const save = useAction((next: BuildingDraft) =>
    editingId ? api.updateBuilding(editingId, next) : api.createBuilding(next),
  );
  const [parameters, setParameters] = useState<PreviewParameter[]>([]);

  const categories = data.data?.[0] ?? [];
  const devices = data.data?.[1] ?? [];
  const buildings = data.data?.[2] ?? [];

  const goTo = async (target: Step) => {
    if (target > 1) {
      const basics = validateBasics(draft);
      if (basics.length > 0) {
        setErrors(basics);
        setStep(1);
        return;
      }
    }
    if (target > 2) {
      const deviceErrors = validateDevices(draft, devices);
      if (deviceErrors.length > 0) {
        setErrors(deviceErrors);
        setStep(2);
        return;
      }
    }
    setErrors([]);
    setStep(target);
    if (target === 3) {
      setParameters([]);
      const result = await preview.run(draft);
      if (result) {
        setParameters(result.parameters);
      }
    }
  };

  const submit = async () => {
    const summary = await save.run(draft);
    if (summary) {
      navigate(`/?scenario=${encodeURIComponent(summary.id)}`);
    }
  };

  const startFrom = (next: BuildingDraft, id: string | null = null) => {
    setDraft(next);
    setEditingId(id);
    setErrors([]);
    setStep(1);
    preview.reset();
    save.reset();
  };

  if (data.loading) {
    return <Loader label="Wczytywanie katalogu i budynkow..." />;
  }
  if (data.error) {
    return <ErrorBanner message={data.error} onRetry={data.reload} />;
  }

  return (
    <div className="grid gap-6 xl:grid-cols-[minmax(0,1fr)_420px]">
      <Card
        title={editingId ? `Edycja budynku: ${draft.name}` : 'Kreator budynku'}
        action={
          <button
            type="button"
            className="btn-ghost text-xs"
            onClick={() => startFrom(defaultDraft())}
          >
            Zacznij od nowa
          </button>
        }
      >
        <p className="mb-4 text-xs text-slate-500">
          {role === 'guest'
            ? 'Budynek goscia istnieje tylko w tej sesji - nie jest zapisywany w bazie.'
            : 'Twoje budynki widzisz tylko Ty. Trzech konfiguracji domyslnych nie mozna zmieniac, ale mozna ich uzyc jako szablonu.'}
        </p>
        <ol className="mb-5 flex flex-wrap gap-2" aria-label="Kroki kreatora">
          {STEPS.map((item) => (
            <li key={item.step}>
              <button
                type="button"
                onClick={() => void goTo(item.step)}
                className={`rounded-lg px-3 py-1.5 text-sm transition-colors ${
                  step === item.step
                    ? 'bg-sky-500/20 text-sky-200'
                    : 'bg-slate-800 text-slate-400 hover:bg-slate-700'
                }`}
              >
                {item.step}. {item.label}
              </button>
            </li>
          ))}
        </ol>

        {step === 1 && <StepBasics draft={draft} devices={devices} onChange={setDraft} />}
        {step === 2 && (
          <StepDevices
            draft={draft}
            categories={categories}
            devices={devices}
            onChange={setDraft}
          />
        )}
        {step === 3 && (
          <div className="space-y-4">
            {preview.pending && <Loader label="Wyliczanie parametrow budynku..." />}
            {preview.error && <ErrorBanner message={preview.error} />}
            {parameters.length > 0 && <PreviewTable parameters={parameters} />}
            {save.error && <ErrorBanner message={save.error} />}
          </div>
        )}

        <div className="mt-5 space-y-3">
          <ErrorList errors={errors} />
          <div className="flex flex-wrap gap-3">
            {step > 1 && (
              <button
                type="button"
                className="btn-secondary"
                onClick={() => void goTo((step - 1) as Step)}
              >
                Wstecz
              </button>
            )}
            {step < 3 ? (
              <button
                type="button"
                className="btn-primary"
                onClick={() => void goTo((step + 1) as Step)}
              >
                Dalej
              </button>
            ) : (
              <button
                type="button"
                className="btn-primary"
                disabled={save.pending || preview.pending || parameters.length === 0}
                onClick={() => void submit()}
              >
                {save.pending
                  ? 'Zapisuje...'
                  : editingId
                    ? 'Zapisz zmiany i przejdz do symulacji'
                    : 'Zapisz i przejdz do symulacji'}
              </button>
            )}
          </div>
        </div>
      </Card>

      <BuildingList
        buildings={buildings}
        onTemplate={(next) => startFrom(next)}
        onEdit={(view) => startFrom({ ...view.spec }, view.spec.id)}
        onChanged={() => {
          setEditingId(null);
          data.reload();
        }}
      />
    </div>
  );
}
