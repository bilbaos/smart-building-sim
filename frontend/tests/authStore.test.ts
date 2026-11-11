/**
 * Testy magazynu sesji: logowanie, wylogowanie, wygasniecie sesji i porownania
 * goscia pamietane wylacznie w biezacej sesji przegladarki.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { ComparisonReport, Me } from '@/api/types';
import { useAuthStore } from '@/store/useAuthStore';

const GUEST: Me = { role: 'guest', login: null, user_id: null, csrf_token: 'csrf-guest' };
const USER: Me = { role: 'user', login: 'jan', user_id: 2, csrf_token: 'csrf-user' };

function respond(status: number, body?: unknown): Response {
  return new Response(body === undefined ? null : JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

function report(id: string): ComparisonReport {
  const run = { strategy: 'naive' } as ComparisonReport['baseline'];
  return {
    comparison_id: id,
    scenario_id: 'default',
    tariff_id: 'tauron_g13s',
    tariff_name: 'TAURON',
    start: '2026-01-12T00:00:00',
    days: 7,
    seed: 0,
    baseline: run,
    optimized: { ...run, strategy: 'price_aware_rule' },
    savings: {
      cost_saving_pln: 21,
      cost_saving_percent: 15,
      variable_saving_pln: 21,
      variable_saving_percent: 16,
      price_reduction_pln_per_kwh: 0.1,
      price_reduction_percent: 15,
      energy_delta_kwh: 0,
      energy_delta_percent: 0,
      peak_delta_kw: 0,
      co2_saving_kg: 0,
      low_price_zone_share_delta: 0.2,
      monthly_saving_pln: 90,
      annual_saving_pln: 1000,
    },
    comparable: true,
    notes: [],
  };
}

const fetchMock = vi.fn<typeof fetch>();

beforeEach(() => {
  vi.stubGlobal('fetch', fetchMock);
  useAuthStore.setState({ status: 'loading', me: null, sessionComparisons: [] });
});

afterEach(() => {
  fetchMock.mockReset();
  vi.unstubAllGlobals();
});

describe('magazyn sesji', () => {
  it('bez ciasteczka sesji przechodzi do ekranu logowania', async () => {
    fetchMock.mockResolvedValueOnce(respond(401, { detail: 'Zaloguj sie' }));

    await useAuthStore.getState().load();

    expect(useAuthStore.getState().status).toBe('anonymous');
  });

  it('po zalogowaniu wysyla token CSRF w operacjach zmieniajacych stan', async () => {
    fetchMock.mockResolvedValueOnce(respond(200, USER)).mockResolvedValueOnce(respond(204));

    await useAuthStore.getState().login({ login: 'jan', password: 'Tajne-Haslo-2026' });
    await useAuthStore.getState().logout();

    const [, loginInit] = fetchMock.mock.calls[0];
    const [, logoutInit] = fetchMock.mock.calls[1];
    expect((loginInit?.headers as Record<string, string>)['X-CSRF-Token']).toBeTruthy();
    expect((logoutInit?.headers as Record<string, string>)['X-CSRF-Token']).toBe('csrf-user');
    expect(logoutInit?.credentials).toBe('same-origin');
    expect(useAuthStore.getState().status).toBe('anonymous');
  });

  it('pamieta porownania goscia tylko do konca sesji', async () => {
    fetchMock.mockResolvedValueOnce(respond(201, GUEST)).mockResolvedValueOnce(respond(204));
    await useAuthStore.getState().continueAsGuest();

    useAuthStore.getState().rememberComparison(report('cmp-1'));
    useAuthStore.getState().rememberComparison(report('cmp-2'));
    useAuthStore.getState().rememberComparison(report('cmp-1'));

    expect(useAuthStore.getState().sessionComparisons.map((item) => item.id)).toEqual([
      'cmp-1',
      'cmp-2',
    ]);
    expect(useAuthStore.getState().sessionComparisons[0].cost_saving_pln).toBe(21);

    await useAuthStore.getState().logout();
    expect(useAuthStore.getState().sessionComparisons).toEqual([]);
  });

  it('wygasniecie sesji wraca do ekranu logowania', async () => {
    fetchMock.mockResolvedValueOnce(respond(200, USER));
    await useAuthStore.getState().load();

    useAuthStore.getState().expire();

    expect(useAuthStore.getState()).toMatchObject({ status: 'anonymous', me: null });
  });
});
