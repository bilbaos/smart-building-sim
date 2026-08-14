/**
 * Stan przebiegu ogladanego na zywo.
 *
 * Szereg czasowy jest przechowywany jako bufor cykliczny - panel pokazuje ostatnie
 * kilkadziesiat godzin symulacji, wiec trzymanie calej historii w pamieci
 * przegladarki byloby zbedne i kosztowne przy dlugich przebiegach.
 */

import { create } from 'zustand';

import type { DeviceSnapshot, TelemetryFrame, TickSample } from '@/api/types';

const MAX_SAMPLES = 720;

export interface LiveMeta {
  scenarioId: string;
  tariffId: string;
  strategy: string;
  start: string | null;
  end: string | null;
}

interface SimulationState {
  runId: string | null;
  status: string;
  progress: number;
  connected: boolean;
  error: string | null;
  meta: LiveMeta;
  devices: DeviceSnapshot[];
  samples: TickSample[];
  lastSample: TickSample | null;

  startRun: (runId: string) => void;
  applyFrame: (frame: TelemetryFrame) => void;
  setConnected: (connected: boolean) => void;
  setError: (error: string | null) => void;
  reset: () => void;
}

const EMPTY_META: LiveMeta = {
  scenarioId: '',
  tariffId: '',
  strategy: '',
  start: null,
  end: null,
};

export const useSimulationStore = create<SimulationState>((set) => ({
  runId: null,
  status: 'idle',
  progress: 0,
  connected: false,
  error: null,
  meta: EMPTY_META,
  devices: [],
  samples: [],
  lastSample: null,

  startRun: (runId) =>
    set({
      runId,
      status: 'running',
      progress: 0,
      error: null,
      devices: [],
      samples: [],
      lastSample: null,
    }),

  applyFrame: (frame) =>
    set((state) => {
      if (frame.type === 'error') {
        return { error: frame.message ?? 'Nieznany blad telemetrii' };
      }

      if (frame.type === 'hello') {
        return {
          status: frame.status ?? state.status,
          progress: frame.progress ?? state.progress,
          devices: frame.devices ?? state.devices,
          meta: {
            scenarioId: frame.scenario_id ?? state.meta.scenarioId,
            tariffId: frame.tariff_id ?? state.meta.tariffId,
            strategy: frame.strategy ?? state.meta.strategy,
            start: frame.start ?? state.meta.start,
            end: frame.end ?? state.meta.end,
          },
        };
      }

      if (frame.type !== 'tick' || !frame.sample) {
        return {};
      }

      const samples = [...state.samples, frame.sample];
      if (samples.length > MAX_SAMPLES) {
        samples.splice(0, samples.length - MAX_SAMPLES);
      }

      return {
        status: frame.status ?? state.status,
        progress: frame.progress ?? state.progress,
        devices: frame.devices ?? state.devices,
        samples,
        lastSample: frame.sample,
      };
    }),

  setConnected: (connected) => set({ connected }),
  setError: (error) => set({ error }),

  reset: () =>
    set({
      runId: null,
      status: 'idle',
      progress: 0,
      connected: false,
      error: null,
      meta: EMPTY_META,
      devices: [],
      samples: [],
      lastSample: null,
    }),
}));
