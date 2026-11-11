/**
 * Biezaca sesja: konto (uzytkownik, administrator) albo gosc.
 *
 * Ciasteczko sesji jest httpOnly, wiec przegladarka nie zna jego tresci - stan
 * sesji odczytujemy z ``/api/auth/me``. Gosc nie ma historii w bazie, dlatego
 * porownania uruchomione w tej sesji pamietamy tylko tutaj (znikaja po wylogowaniu
 * albo odswiezeniu strony, tak jak dane goscia po stronie serwera).
 */

import { create } from 'zustand';

import { ApiError, api, setCsrfToken } from '@/api/client';
import type { ComparisonReport, ComparisonSummary, Credentials, Me } from '@/api/types';

export type AuthStatus = 'loading' | 'anonymous' | 'authenticated';

interface AuthState {
  status: AuthStatus;
  me: Me | null;
  sessionComparisons: ComparisonSummary[];

  load: () => Promise<void>;
  login: (credentials: Credentials) => Promise<void>;
  register: (credentials: Credentials) => Promise<void>;
  continueAsGuest: () => Promise<void>;
  logout: () => Promise<void>;
  /** Sesja wygasla po stronie serwera (odpowiedz 401). */
  expire: () => void;
  rememberComparison: (report: ComparisonReport) => void;
}

/** Skrot porownania w ksztalcie listy z backendu - dla widoku wyboru porownania. */
export function comparisonSummary(report: ComparisonReport): ComparisonSummary {
  return {
    id: report.comparison_id,
    created_at: new Date().toISOString(),
    scenario_id: report.scenario_id,
    tariff_id: report.tariff_id,
    start: report.start,
    days: report.days,
    seed: report.seed,
    baseline_strategy: report.baseline.strategy,
    optimized_strategy: report.optimized.strategy,
    cost_saving_pln: report.savings.cost_saving_pln,
    cost_saving_percent: report.savings.cost_saving_percent,
    price_reduction_pln_per_kwh: report.savings.price_reduction_pln_per_kwh,
    annual_saving_pln: report.savings.annual_saving_pln,
    comparable: report.comparable,
  };
}

export const useAuthStore = create<AuthState>((set, get) => {
  const signedIn = (me: Me) => {
    setCsrfToken(me.csrf_token);
    set({ status: 'authenticated', me, sessionComparisons: [] });
  };
  const signedOut = () => {
    setCsrfToken(null);
    set({ status: 'anonymous', me: null, sessionComparisons: [] });
  };

  return {
    status: 'loading',
    me: null,
    sessionComparisons: [],

    load: async () => {
      try {
        signedIn(await api.me());
      } catch (cause) {
        if (cause instanceof ApiError && cause.status === 401) {
          signedOut();
          return;
        }
        throw cause;
      }
    },
    login: async (credentials) => signedIn(await api.login(credentials)),
    register: async (credentials) => signedIn(await api.register(credentials)),
    continueAsGuest: async () => signedIn(await api.continueAsGuest()),
    logout: async () => {
      try {
        await api.logout();
      } finally {
        signedOut();
      }
    },
    expire: () => {
      if (get().status === 'authenticated') {
        signedOut();
      }
    },
    rememberComparison: (report) =>
      set((state) => ({
        sessionComparisons: [
          comparisonSummary(report),
          ...state.sessionComparisons.filter((item) => item.id !== report.comparison_id),
        ],
      })),
  };
});
