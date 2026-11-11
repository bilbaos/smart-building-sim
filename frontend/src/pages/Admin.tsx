/**
 * Panel administratora: urzadzenia do zatwierdzenia, cenniki, konta, wszystkie przebiegi.
 *
 * Trasa jest ukryta przed innymi rolami, ale o dostepie decyduje backend - kazdy
 * endpoint ``/api/admin`` wymaga roli administratora i odpowiada 403 pozostalym.
 */

import { useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';

import { api } from '@/api/client';
import type {
  AdminDeviceAction,
  CatalogDevice,
  DeviceStatus,
  TariffDefinition,
  UserDeletionSummary,
  Zone,
} from '@/api/types';
import { Badge, Card, EmptyState, ErrorBanner, Loader } from '@/components/ui';
import { useAction, useResource } from '@/hooks/useAsync';
import {
  DEVICE_STATUS_CLASSES,
  DEVICE_STATUS_LABELS,
  REVIEW_LABELS,
  deviceStatus,
  reviewActions,
} from '@/lib/access';
import { formatDateTime, formatNumber, formatPln } from '@/lib/format';
import {
  FIXED_FEE_LABELS,
  applyDraft,
  describeChanges,
  draftFromDefinition,
  rateKey,
  type FixedFeeKey,
  type PriceDraft,
} from '@/lib/tariffEditor';
import { zoneLabel } from '@/lib/zones';
import { useAuthStore } from '@/store/useAuthStore';

type Tab = 'devices' | 'tariffs' | 'users' | 'runs';

const TABS: Array<{ id: Tab; label: string }> = [
  { id: 'devices', label: 'Urzadzenia' },
  { id: 'tariffs', label: 'Cenniki taryf' },
  { id: 'users', label: 'Uzytkownicy' },
  { id: 'runs', label: 'Wszystkie przebiegi' },
];

function TabButton({ active, onClick, children }: {
  active: boolean;
  onClick: () => void;
  children: string;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={`rounded-lg px-3 py-1.5 text-sm transition-colors ${
        active ? 'bg-sky-500/20 text-sky-200' : 'bg-slate-800 text-slate-300 hover:bg-slate-700'
      }`}
    >
      {children}
    </button>
  );
}

export function Admin() {
  const [tab, setTab] = useState<Tab>('devices');
  return (
    <div className="space-y-6">
      <div className="flex flex-wrap gap-1.5">
        {TABS.map((item) => (
          <TabButton key={item.id} active={tab === item.id} onClick={() => setTab(item.id)}>
            {item.label}
          </TabButton>
        ))}
      </div>
      {tab === 'devices' && <DeviceReview />}
      {tab === 'tariffs' && <TariffEditor />}
      {tab === 'users' && <Users />}
      {tab === 'runs' && <AllRuns />}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Urzadzenia
// ---------------------------------------------------------------------------

const STATUS_FILTERS: Array<{ id: DeviceStatus | ''; label: string }> = [
  { id: 'pending', label: 'oczekujace na zatwierdzenie' },
  { id: '', label: 'wszystkie' },
  { id: 'private', label: 'prywatne uzytkownikow' },
  { id: 'approved', label: 'globalne' },
  { id: 'rejected', label: 'odrzucone' },
];

function DeviceReview() {
  const [filter, setFilter] = useState<DeviceStatus | ''>('pending');
  const devices = useResource(() => api.adminDevices(filter || undefined), [filter]);
  const review = useAction((device: CatalogDevice, action: AdminDeviceAction, note: string) =>
    api.reviewDevice(device.id, action, note),
  );

  const decide = async (device: CatalogDevice, action: AdminDeviceAction) => {
    let note = '';
    if (action === 'reject') {
      const answer = window.prompt(`Powod odrzucenia "${device.name}" (zobaczy go autor):`, '');
      if (answer === null) {
        return;
      }
      note = answer;
    } else if (action === 'revoke') {
      const question = `Cofnac zatwierdzenie "${device.name}"? Urzadzenie wroci do prywatnych autora.`;
      if (!window.confirm(question)) {
        return;
      }
    }
    review.reset();
    if (await review.run(device, action, note)) {
      devices.reload();
    }
  };

  return (
    <Card
      title={`Urzadzenia (${devices.data?.length ?? 0})`}
      action={
        <select
          className="rounded-lg border border-slate-700 bg-slate-900 px-2 py-1 text-xs text-slate-200"
          value={filter}
          onChange={(event) => setFilter(event.target.value as DeviceStatus | '')}
          aria-label="Filtr statusu"
        >
          {STATUS_FILTERS.map((item) => (
            <option key={item.id} value={item.id}>
              {item.label}
            </option>
          ))}
        </select>
      }
    >
      <p className="mb-3 text-xs text-slate-500">
        Przeplyw: prywatne (widzi tylko autor) - zgloszone przez autora - globalne po
        zatwierdzeniu albo odrzucone z uzasadnieniem. Zatwierdzenie mozna cofnac, jesli
        urzadzenia nie uzywaja budynki innych uzytkownikow.
      </p>
      {review.error && (
        <div className="mb-3">
          <ErrorBanner message={review.error} />
        </div>
      )}
      {devices.loading && <Loader label="Wczytywanie urzadzen..." />}
      {devices.error && <ErrorBanner message={devices.error} onRetry={devices.reload} />}
      {devices.data && devices.data.length === 0 && (
        <EmptyState title="Brak urzadzen" description="Zaden rekord nie pasuje do filtra." />
      )}
      {devices.data && devices.data.length > 0 && (
        <ul className="space-y-2">
          {devices.data.map((device) => {
            const status = deviceStatus(device);
            return (
              <li
                key={device.id}
                className="rounded-lg border border-slate-800 bg-slate-900/40 p-3"
              >
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div>
                    <p className="text-sm font-medium text-slate-100">{device.name}</p>
                    <p className="mt-0.5 font-mono text-xs text-slate-500">
                      {device.id} - {device.category}
                    </p>
                    <p className="mt-0.5 text-xs text-slate-400">
                      wlasciciel: {device.owner_login ?? 'brak (globalne)'}, autor:{' '}
                      {device.author_login ?? 'system'}
                      {device.updated_at && `, zmiana ${formatDateTime(device.updated_at)}`}
                    </p>
                  </div>
                  <div className="flex flex-wrap items-center gap-2">
                    <Badge className={DEVICE_STATUS_CLASSES[status]}>
                      {DEVICE_STATUS_LABELS[status]}
                    </Badge>
                    {reviewActions(device).map((action) => (
                      <button
                        key={action}
                        type="button"
                        className={`btn-ghost px-2 py-1 text-xs ${
                          action === 'approve' ? 'text-emerald-300' : 'text-rose-300'
                        }`}
                        disabled={review.pending}
                        onClick={() => void decide(device, action)}
                      >
                        {REVIEW_LABELS[action]}
                      </button>
                    ))}
                  </div>
                </div>
                {device.review_note && (
                  <p className="mt-2 text-xs text-slate-400">Uwaga: {device.review_note}</p>
                )}
                <dl className="mt-2 grid gap-x-4 gap-y-1 text-xs sm:grid-cols-3">
                  {Object.entries(device.values).map(([key, value]) => (
                    <div key={key} className="flex justify-between gap-3">
                      <dt className="text-slate-500">{key}</dt>
                      <dd className="font-mono text-slate-300">{value ?? '-'}</dd>
                    </div>
                  ))}
                </dl>
              </li>
            );
          })}
        </ul>
      )}
    </Card>
  );
}

// ---------------------------------------------------------------------------
// Cenniki
// ---------------------------------------------------------------------------

function PriceInput({
  label,
  value,
  error,
  onChange,
}: {
  label: string;
  value: string;
  error?: string;
  onChange: (value: string) => void;
}) {
  return (
    <label className="block">
      <span className="field-label">{label}</span>
      <input
        className="field-input font-mono"
        inputMode="decimal"
        value={value}
        onChange={(event) => onChange(event.target.value)}
      />
      {error && <span className="mt-1 block text-xs text-rose-300">{error}</span>}
    </label>
  );
}

function TariffEditor() {
  const tariffs = useResource(() => api.tariffs(), []);
  const [tariffId, setTariffId] = useState('');
  useEffect(() => {
    if (!tariffId && tariffs.data && tariffs.data.length > 0) {
      setTariffId(tariffs.data[0].id);
    }
  }, [tariffs.data, tariffId]);

  const details = useResource(
    () =>
      tariffId
        ? Promise.all([api.tariffDefinition(tariffId), api.tariffVersions(tariffId)])
        : Promise.resolve(null),
    [tariffId],
  );

  if (tariffs.loading) {
    return <Loader label="Wczytywanie taryf..." />;
  }
  if (tariffs.error) {
    return <ErrorBanner message={tariffs.error} onRetry={tariffs.reload} />;
  }

  return (
    <div className="space-y-6">
      <Card title="Taryfa">
        <select
          className="field-input max-w-md"
          value={tariffId}
          onChange={(event) => setTariffId(event.target.value)}
        >
          {(tariffs.data ?? []).map((item) => (
            <option key={item.id} value={item.id}>
              {item.name} {item.version ? `(wersja ${item.version})` : ''}
            </option>
          ))}
        </select>
        <p className="mt-2 text-xs text-slate-500">
          Zapis tworzy nowa wersje cennika. Nowe symulacje licza sie wedlug najnowszej wersji,
          a kazdy zapisany przebieg pamieta wersje, z ktora go policzono - stare wyniki sie nie
          zmieniaja.
        </p>
      </Card>

      {details.loading && <Loader label="Wczytywanie cennika..." />}
      {details.error && <ErrorBanner message={details.error} onRetry={details.reload} />}
      {details.data && (
        <>
          <PriceForm
            key={`${tariffId}-${details.data[1][0]?.version ?? 0}`}
            definition={details.data[0]}
            onPublished={() => {
              details.reload();
              tariffs.reload();
            }}
          />
          <Card title="Historia wersji">
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b border-slate-800 text-left text-xs uppercase tracking-wide text-slate-500">
                  <th className="py-2 pr-3 font-medium">Wersja</th>
                  <th className="py-2 pr-3 font-medium">Obowiazuje od</th>
                  <th className="py-2 pr-3 font-medium">Dodano</th>
                  <th className="py-2 pr-3 font-medium">Autor</th>
                  <th className="py-2 font-medium">Opis zmiany</th>
                </tr>
              </thead>
              <tbody>
                {details.data[1].map((version) => (
                  <tr key={version.version} className="border-b border-slate-800/60 last:border-0">
                    <td className="py-2 pr-3 font-mono text-slate-200">v{version.version}</td>
                    <td className="py-2 pr-3 text-slate-300">{version.valid_from}</td>
                    <td className="py-2 pr-3 text-slate-400">
                      {formatDateTime(version.created_at)}
                    </td>
                    <td className="py-2 pr-3 text-slate-400">{version.created_by ?? 'seed'}</td>
                    <td className="py-2 text-slate-400">{version.note || '-'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </Card>
        </>
      )}
    </div>
  );
}

function PriceForm({
  definition,
  onPublished,
}: {
  definition: TariffDefinition;
  onPublished: () => void;
}) {
  const [draft, setDraft] = useState<PriceDraft>(() => draftFromDefinition(definition));
  const [note, setNote] = useState('');
  const [errors, setErrors] = useState<Record<string, string>>({});
  const publish = useAction((next: TariffDefinition) =>
    api.publishTariffVersion(definition.id, next, note.trim()),
  );

  const preview = useMemo(() => applyDraft(definition, draft), [definition, draft]);
  const changes = preview.definition ? describeChanges(definition, preview.definition) : [];

  const setRate = (setId: string, zone: Zone, part: 'energy' | 'distribution', value: string) => {
    const current = draft.rates[setId]?.[zone] ?? { energy: '', distribution: '' };
    setDraft({
      ...draft,
      rates: {
        ...draft.rates,
        [setId]: { ...draft.rates[setId], [zone]: { ...current, [part]: value } },
      },
    });
  };

  const submit = async () => {
    const result = applyDraft(definition, draft);
    setErrors(result.errors);
    if (!result.definition) {
      return;
    }
    if (await publish.run(result.definition)) {
      setNote('');
      onPublished();
    }
  };

  return (
    <Card title={`Edycja cennika: ${definition.name}`}>
      <form
        className="space-y-5"
        onSubmit={(event) => {
          event.preventDefault();
          void submit();
        }}
      >
        <div>
          <p className="card-title mb-2">Stawki za energie i dystrybucje [zl/kWh brutto]</p>
          <div className="space-y-4">
            {Object.entries(definition.price_sets).map(([setId, priceSet]) => (
              <div key={setId} className="rounded-lg border border-slate-800 p-3">
                <p className="mb-2 text-sm text-slate-200">{priceSet.label}</p>
                <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
                  {(Object.keys(priceSet.rates) as Zone[]).map((zone) => (
                    <div key={zone} className="grid grid-cols-2 gap-2">
                      <PriceInput
                        label={`${zoneLabel(zone, definition.zones)} - energia`}
                        value={draft.rates[setId]?.[zone]?.energy ?? ''}
                        error={errors[rateKey(setId, zone, 'energy')]}
                        onChange={(value) => setRate(setId, zone, 'energy', value)}
                      />
                      <PriceInput
                        label="dystrybucja"
                        value={draft.rates[setId]?.[zone]?.distribution ?? ''}
                        error={errors[rateKey(setId, zone, 'distribution')]}
                        onChange={(value) => setRate(setId, zone, 'distribution', value)}
                      />
                    </div>
                  ))}
                </div>
              </div>
            ))}
          </div>
        </div>

        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
          {(Object.keys(FIXED_FEE_LABELS) as FixedFeeKey[]).map((key) => (
            <PriceInput
              key={key}
              label={`${FIXED_FEE_LABELS[key]} [zl/mies.]`}
              value={draft.fixedFees[key]}
              error={errors[`fixed.${key}`]}
              onChange={(value) =>
                setDraft({ ...draft, fixedFees: { ...draft.fixedFees, [key]: value } })
              }
            />
          ))}
          <PriceInput
            label="Odsprzedaz [zl/kWh]"
            value={draft.feedIn}
            error={errors.feedIn}
            onChange={(value) => setDraft({ ...draft, feedIn: value })}
          />
          <label className="block">
            <span className="field-label">Obowiazuje od</span>
            <input
              type="date"
              className="field-input"
              value={draft.validFrom}
              onChange={(event) => setDraft({ ...draft, validFrom: event.target.value })}
            />
            {errors.validFrom && (
              <span className="mt-1 block text-xs text-rose-300">{errors.validFrom}</span>
            )}
          </label>
        </div>

        <label className="block">
          <span className="field-label">Opis zmiany (opcjonalnie)</span>
          <input
            className="field-input"
            placeholder="np. nowa taryfa URE od 1 lipca"
            value={note}
            maxLength={500}
            onChange={(event) => setNote(event.target.value)}
          />
        </label>

        {changes.length > 0 && (
          <div className="rounded-lg border border-sky-500/30 bg-sky-500/5 p-3 text-xs text-sky-200">
            <p className="mb-1 font-medium">Zmiany wzgledem obowiazujacej wersji:</p>
            <ul className="list-inside list-disc space-y-0.5">
              {changes.map((item) => (
                <li key={item}>{item}</li>
              ))}
            </ul>
          </div>
        )}

        <div className="flex flex-wrap gap-3">
          <button
            type="submit"
            className="btn-primary"
            disabled={publish.pending || changes.length === 0}
          >
            {publish.pending ? 'Zapisuje...' : 'Opublikuj nowa wersje cennika'}
          </button>
          <button
            type="button"
            className="btn-ghost"
            disabled={changes.length === 0}
            onClick={() => {
              setDraft(draftFromDefinition(definition));
              setErrors({});
            }}
          >
            Przywroc obowiazujace ceny
          </button>
        </div>
        {publish.error && <ErrorBanner message={publish.error} />}
      </form>
    </Card>
  );
}

// ---------------------------------------------------------------------------
// Uzytkownicy
// ---------------------------------------------------------------------------

function Users() {
  const me = useAuthStore((state) => state.me);
  const users = useResource(() => api.adminUsers(), []);
  const remove = useAction((userId: number) => api.deleteUser(userId));
  const [deleted, setDeleted] = useState<UserDeletionSummary | null>(null);

  const deleteUser = async (userId: number, login: string) => {
    const question =
      `Usunac konto "${login}"? Zostana usuniete jego prywatne urzadzenia, budynki, ` +
      'przebiegi i porownania. Urzadzenia zatwierdzone jako globalne zostana w katalogu.';
    if (!window.confirm(question)) {
      return;
    }
    remove.reset();
    const result = await remove.run(userId);
    if (result) {
      setDeleted(result);
      users.reload();
    }
  };

  return (
    <Card title={`Uzytkownicy (${users.data?.length ?? 0})`}>
      {deleted && (
        <p className="mb-3 rounded-lg border border-emerald-500/30 bg-emerald-500/5 p-3 text-xs text-emerald-200">
          Usunieto konto {deleted.login}: {deleted.private_devices} prywatnych urzadzen,{' '}
          {deleted.configurations} budynkow, {deleted.runs} przebiegow, {deleted.comparisons}{' '}
          porownan. W katalogu zostalo {deleted.kept_global_devices} urzadzen globalnych autora.
        </p>
      )}
      {remove.error && (
        <div className="mb-3">
          <ErrorBanner message={remove.error} />
        </div>
      )}
      {users.loading && <Loader label="Wczytywanie kont..." />}
      {users.error && <ErrorBanner message={users.error} onRetry={users.reload} />}
      {users.data && (
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b border-slate-800 text-left text-xs uppercase tracking-wide text-slate-500">
                <th className="py-2 pr-3 font-medium">Login</th>
                <th className="py-2 pr-3 font-medium">Rola</th>
                <th className="py-2 pr-3 font-medium">Utworzono</th>
                <th className="py-2 pr-3 text-right font-medium">Urzadzenia</th>
                <th className="py-2 pr-3 text-right font-medium">Budynki</th>
                <th className="py-2 pr-3 text-right font-medium">Przebiegi</th>
                <th className="py-2 pr-3 text-right font-medium">Porownania</th>
                <th className="py-2" />
              </tr>
            </thead>
            <tbody>
              {users.data.map((user) => {
                const self = user.id === me?.user_id;
                return (
                  <tr key={user.id} className="border-b border-slate-800/60 last:border-0">
                    <td className="py-2 pr-3 text-slate-200">
                      {user.login}
                      {self && <span className="ml-1 text-xs text-slate-500">(Ty)</span>}
                    </td>
                    <td className="py-2 pr-3 text-slate-400">{user.role}</td>
                    <td className="py-2 pr-3 text-slate-400">{formatDateTime(user.created_at)}</td>
                    <td className="py-2 pr-3 text-right font-mono text-slate-300">{user.devices}</td>
                    <td className="py-2 pr-3 text-right font-mono text-slate-300">
                      {user.configurations}
                    </td>
                    <td className="py-2 pr-3 text-right font-mono text-slate-300">{user.runs}</td>
                    <td className="py-2 pr-3 text-right font-mono text-slate-300">
                      {user.comparisons}
                    </td>
                    <td className="py-2 text-right">
                      <button
                        type="button"
                        className="btn-ghost text-xs text-rose-300"
                        disabled={self || remove.pending}
                        title={self ? 'Nie mozna usunac wlasnego konta' : undefined}
                        onClick={() => void deleteUser(user.id, user.login)}
                      >
                        Usun
                      </button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
}

// ---------------------------------------------------------------------------
// Przebiegi
// ---------------------------------------------------------------------------

function AllRuns() {
  const data = useResource(() => Promise.all([api.adminRuns(), api.adminComparisons()]), []);

  if (data.loading) {
    return <Loader label="Wczytywanie przebiegow..." />;
  }
  if (data.error || !data.data) {
    return <ErrorBanner message={data.error ?? 'Brak danych'} onRetry={data.reload} />;
  }
  const [runs, comparisons] = data.data;

  return (
    <div className="space-y-6">
      <Card title={`Porownania (${comparisons.length})`}>
        {comparisons.length === 0 ? (
          <EmptyState title="Brak porownan" description="Nikt jeszcze nie uruchomil porownania." />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b border-slate-800 text-left text-xs uppercase tracking-wide text-slate-500">
                  <th className="py-2 pr-3 font-medium">Uruchomiono</th>
                  <th className="py-2 pr-3 font-medium">Wlasciciel</th>
                  <th className="py-2 pr-3 font-medium">Scenariusz / taryfa</th>
                  <th className="py-2 pr-3 text-right font-medium">Oszczednosc</th>
                  <th className="py-2" />
                </tr>
              </thead>
              <tbody>
                {comparisons.map((item) => (
                  <tr key={item.id} className="border-b border-slate-800/60 last:border-0">
                    <td className="py-2 pr-3 text-slate-300">{formatDateTime(item.created_at)}</td>
                    <td className="py-2 pr-3 text-slate-300">{item.owner_login ?? 'system'}</td>
                    <td className="py-2 pr-3 text-slate-400">
                      {item.scenario_id} / {item.tariff_id}
                      {item.tariff_version ? ` v${item.tariff_version}` : ''}
                    </td>
                    <td className="py-2 pr-3 text-right font-mono text-emerald-300">
                      {formatPln(item.cost_saving_pln)} ({formatNumber(item.cost_saving_percent, 1)}%)
                    </td>
                    <td className="py-2 text-right">
                      <Link className="btn-ghost text-xs" to={`/comparison/${item.id}`}>
                        Otworz
                      </Link>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      <Card title={`Przebiegi (${runs.length})`}>
        {runs.length === 0 ? (
          <EmptyState title="Brak przebiegow" description="Nikt jeszcze nie uruchomil symulacji." />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b border-slate-800 text-left text-xs uppercase tracking-wide text-slate-500">
                  <th className="py-2 pr-3 font-medium">Uruchomiono</th>
                  <th className="py-2 pr-3 font-medium">Wlasciciel</th>
                  <th className="py-2 pr-3 font-medium">Przebieg</th>
                  <th className="py-2 pr-3 text-right font-medium">Koszt</th>
                  <th className="py-2 pr-3 text-right font-medium">Czas obliczen</th>
                  <th className="py-2" />
                </tr>
              </thead>
              <tbody>
                {runs.map((item) => (
                  <tr key={item.id} className="border-b border-slate-800/60 last:border-0">
                    <td className="py-2 pr-3 text-slate-300">{formatDateTime(item.created_at)}</td>
                    <td className="py-2 pr-3 text-slate-300">{item.owner_login ?? 'system'}</td>
                    <td className="py-2 pr-3 text-slate-400">
                      {item.label || item.scenario_id} - {item.strategy}
                      <span className="ml-1 text-xs text-slate-500">
                        {item.tariff_id}
                        {item.tariff_version ? ` v${item.tariff_version}` : ''}
                      </span>
                    </td>
                    <td className="py-2 pr-3 text-right font-mono text-slate-200">
                      {formatPln(item.total_cost_pln)}
                    </td>
                    <td className="py-2 pr-3 text-right font-mono text-slate-400">
                      {item.duration_ms != null ? `${formatNumber(item.duration_ms / 1000, 1)} s` : '-'}
                    </td>
                    <td className="py-2 text-right">
                      <Link className="btn-ghost text-xs" to={`/dashboard/${item.id}`}>
                        Otworz
                      </Link>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </div>
  );
}
