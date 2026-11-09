/** Wspolna rama aplikacji: nawigacja i kontener tresci. */

import { NavLink, Outlet } from 'react-router-dom';

import { useSimulationStore } from '@/store/useSimulationStore';

const NAV_ITEMS = [
  { to: '/', label: 'Konfiguracja', end: true },
  { to: '/dashboard', label: 'Podglad na zywo', end: false },
  { to: '/comparison', label: 'Porownanie', end: false },
  { to: '/history', label: 'Historia', end: false },
  { to: '/buildings', label: 'Moje budynki', end: false },
  { to: '/devices', label: 'Katalog urzadzen', end: false },
];

export function Layout() {
  const connected = useSimulationStore((state) => state.connected);
  const runId = useSimulationStore((state) => state.runId);

  return (
    <div className="min-h-screen bg-slate-950">
      <header className="border-b border-slate-800 bg-slate-900/60 backdrop-blur">
        <div className="mx-auto flex max-w-[1600px] flex-wrap items-center gap-4 px-6 py-3">
          <div>
            <h1 className="text-sm font-semibold text-slate-100">
              Symulator inteligentnego budynku
            </h1>
            <p className="text-xs text-slate-500">
              Taryfy wielostrefowe: TAURON G13s, PGE G12w, Enea G13active, Energa G12r
            </p>
          </div>

          <nav className="flex gap-1" aria-label="Nawigacja glowna">
            {NAV_ITEMS.map((item) => (
              <NavLink
                key={item.to}
                to={item.to}
                end={item.end}
                className={({ isActive }) =>
                  `rounded-lg px-3 py-1.5 text-sm transition-colors ${
                    isActive
                      ? 'bg-sky-500/15 text-sky-300'
                      : 'text-slate-400 hover:bg-slate-800 hover:text-slate-100'
                  }`
                }
              >
                {item.label}
              </NavLink>
            ))}
          </nav>

          {runId && (
            <div className="ml-auto flex items-center gap-2 text-xs text-slate-400">
              <span
                className={`h-2 w-2 rounded-full ${
                  connected ? 'bg-emerald-400' : 'bg-slate-600'
                }`}
                aria-hidden
              />
              {connected ? 'Telemetria polaczona' : 'Brak polaczenia'}
            </div>
          )}
        </div>
      </header>

      <main className="mx-auto max-w-[1600px] px-6 py-6">
        <Outlet />
      </main>
    </div>
  );
}
