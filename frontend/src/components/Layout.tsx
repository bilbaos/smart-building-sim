/** Wspolna rama aplikacji: nawigacja i kontener tresci. */

import { NavLink, Outlet, useNavigate } from 'react-router-dom';

import { navItems, sessionLabel } from '@/lib/access';
import { useAuthStore } from '@/store/useAuthStore';
import { useSimulationStore } from '@/store/useSimulationStore';

export function Layout() {
  const navigate = useNavigate();
  const connected = useSimulationStore((state) => state.connected);
  const runId = useSimulationStore((state) => state.runId);
  const resetRun = useSimulationStore((state) => state.reset);
  const me = useAuthStore((state) => state.me);
  const logout = useAuthStore((state) => state.logout);

  const signOut = () => {
    const question = 'Dane goscia (budynki, urzadzenia, przebiegi) przepadna. Zakonczyc sesje?';
    if (me?.role === 'guest' && !window.confirm(question)) {
      return;
    }
    resetRun();
    navigate('/');
    // Blad wylogowania (np. sesja juz wygasla) i tak konczy sesje w przegladarce.
    logout().catch(() => undefined);
  };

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

          <nav className="flex flex-wrap gap-1" aria-label="Nawigacja glowna">
            {navItems(me?.role ?? 'guest').map((item) => (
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

          <div className="ml-auto flex items-center gap-4 text-xs text-slate-400">
            {runId && (
              <span className="flex items-center gap-2">
                <span
                  className={`h-2 w-2 rounded-full ${
                    connected ? 'bg-emerald-400' : 'bg-slate-600'
                  }`}
                  aria-hidden
                />
                {connected ? 'Telemetria polaczona' : 'Brak polaczenia'}
              </span>
            )}
            {me && (
              <span className={me.role === 'guest' ? 'text-amber-300' : 'text-slate-300'}>
                {sessionLabel(me)}
              </span>
            )}
            <button type="button" className="btn-ghost px-2 py-1 text-xs" onClick={signOut}>
              {me?.role === 'guest' ? 'Zakoncz sesje goscia' : 'Wyloguj'}
            </button>
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-[1600px] px-6 py-6">
        <Outlet />
      </main>
    </div>
  );
}
