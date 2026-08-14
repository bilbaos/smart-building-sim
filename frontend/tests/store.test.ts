/**
 * Testy magazynu stanu przebiegu na zywo.
 *
 * Najwazniejsza wlasciwoscia jest bufor cykliczny szeregu czasowego: dluga symulacja
 * wysyla dziesiatki tysiecy ramek, a panel ma pokazywac ostatni fragment przy stalym
 * zuzyciu pamieci przegladarki.
 */

import { beforeEach, describe, expect, it } from 'vitest';

import type { TelemetryFrame, TickSample } from '@/api/types';
import { useSimulationStore } from '@/store/useSimulationStore';

function sample(minute: number): TickSample {
  const timestamp = new Date(Date.UTC(2025, 0, 12, 0, minute)).toISOString();
  return {
    timestamp,
    load_kw: 1.2,
    generation_kw: 0,
    storage_kw: 0,
    grid_import_kw: 1.2,
    grid_export_kw: 0,
    price_energy: 0.5,
    price_distribution: 0.2,
    price_total: 0.7,
    zone: 'night',
    step_cost_pln: 0.01,
    cumulative_cost_pln: 0.01 * minute,
    cumulative_import_kwh: 0.02 * minute,
    cumulative_export_kwh: 0,
    indoor_temp_c: 21,
    outdoor_temp_c: 2,
    dhw_temp_c: 50,
    irradiance_w_m2: 0,
    occupants_home: 2,
    device_power_kw: {},
  };
}

const tick = (minute: number): TelemetryFrame => ({
  type: 'tick',
  status: 'running',
  progress: minute / 1000,
  sample: sample(minute),
});

describe('magazyn przebiegu na zywo', () => {
  beforeEach(() => {
    useSimulationStore.getState().reset();
  });

  it('zapamietuje ramke powitalna z opisem przebiegu', () => {
    useSimulationStore.getState().applyFrame({
      type: 'hello',
      status: 'running',
      progress: 0,
      scenario_id: 'default',
      tariff_id: 'tauron_g13s',
      strategy: 'price_aware_rule',
      start: '2025-01-12T00:00:00',
      end: '2025-01-19T00:00:00',
      devices: [],
    });

    const state = useSimulationStore.getState();
    expect(state.status).toBe('running');
    expect(state.meta.scenarioId).toBe('default');
    expect(state.meta.strategy).toBe('price_aware_rule');
  });

  it('dopisuje probki i pamieta ostatnia', () => {
    const store = useSimulationStore.getState();
    store.applyFrame(tick(1));
    store.applyFrame(tick(2));

    const state = useSimulationStore.getState();
    expect(state.samples).toHaveLength(2);
    expect(state.lastSample?.timestamp).toBe(sample(2).timestamp);
  });

  it('ogranicza dlugosc szeregu do rozmiaru bufora', () => {
    const store = useSimulationStore.getState();
    for (let minute = 0; minute < 900; minute += 1) {
      store.applyFrame(tick(minute));
    }

    const state = useSimulationStore.getState();
    expect(state.samples).toHaveLength(720);
    expect(state.samples[state.samples.length - 1].timestamp).toBe(sample(899).timestamp);
    expect(state.samples[0].timestamp).toBe(sample(180).timestamp);
  });

  it('zapisuje komunikat bledu z ramki serwera', () => {
    useSimulationStore.getState().applyFrame({ type: 'error', message: 'przebieg przerwany' });
    expect(useSimulationStore.getState().error).toBe('przebieg przerwany');
  });

  it('ignoruje ramke tick bez probki', () => {
    const store = useSimulationStore.getState();
    store.applyFrame({ type: 'tick', status: 'running' });
    expect(useSimulationStore.getState().samples).toHaveLength(0);
  });
});
