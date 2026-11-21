/**
 * Reczne sterowanie w trwajacym przebiegu.
 *
 * Panel pelni w symulacji role mieszkanca, ktory ingeruje w decyzje automatyki:
 * wymusza start urzadzenia, zmienia nastawe albo pozycje rolet. Zestaw dostepnych
 * polecen wynika z kategorii wybranego urzadzenia, wiec interfejs nie oferuje
 * dzialan, ktorych model i tak by zignorowal.
 */

import { useEffect, useState } from 'react';

import { api } from '@/api/client';
import type { DeviceSnapshot } from '@/api/types';
import { useAction } from '@/hooks/useAsync';
import { detailNumber, detailText } from '@/lib/detail';
import { formatNumber, formatTemp } from '@/lib/format';

import { Card, ErrorBanner } from './ui';

const SPEEDS = [
  { label: '1 min/s', value: 1 },
  { label: '15 min/s', value: 15 },
  { label: '1 h/s', value: 60 },
  { label: '6 h/s', value: 360 },
  { label: 'maks.', value: 3600 },
];

const BLIND_POSITIONS = [
  { label: 'Zamknij', value: 0 },
  { label: 'Polowa', value: 0.5 },
  { label: 'Otworz', value: 1 },
];

const BATTERY_MODES = [
  { label: 'Autokonsumpcja', value: 'self_consumption' },
  { label: 'Plan wg cen i PV', value: 'price_arbitrage' },
  { label: 'Bezczynny', value: 'idle' },
];

interface ControlPanelProps {
  runId: string;
  running: boolean;
  speedMinutesPerSecond: number;
  device: DeviceSnapshot | null;
  onSpeedChange: (value: number) => void;
  onStop: () => void;
}

export function ControlPanel({
  runId,
  running,
  speedMinutesPerSecond,
  device,
  onSpeedChange,
  onStop,
}: ControlPanelProps) {
  const command = useAction((deviceId: string, action: string, payload: unknown) =>
    api.sendCommand(runId, deviceId, action, payload),
  );

  return (
    <Card title="Sterowanie">
      <div className="space-y-4">
        <div>
          <p className="field-label">Tempo symulacji</p>
          <div className="flex flex-wrap gap-1.5">
            {SPEEDS.map((speed) => (
              <button
                key={speed.value}
                type="button"
                disabled={!running}
                onClick={() => onSpeedChange(speed.value)}
                className={`rounded-lg px-2.5 py-1 text-xs transition-colors ${
                  Math.abs(speedMinutesPerSecond - speed.value) < 1e-6
                    ? 'bg-sky-500/20 text-sky-200'
                    : 'bg-slate-800 text-slate-300 hover:bg-slate-700'
                } disabled:opacity-40`}
              >
                {speed.label}
              </button>
            ))}
          </div>
        </div>

        <div>
          <p className="field-label">Przebieg</p>
          <button type="button" className="btn-secondary w-full" disabled={!running} onClick={onStop}>
            Zatrzymaj po biezacym kroku
          </button>
        </div>

        <div>
          <p className="field-label">Wybrane urzadzenie</p>
          {device ? (
            <DeviceControls
              device={device}
              disabled={!running || command.pending}
              onCommand={(action, payload) => {
                void command.run(device.id, action, payload);
              }}
            />
          ) : (
            <p className="text-sm text-slate-500">
              Wybierz urzadzenie na rzucie mieszkania, zeby wydac mu polecenie.
            </p>
          )}
        </div>

        {command.error && <ErrorBanner message={command.error} onRetry={command.reset} />}
      </div>
    </Card>
  );
}

interface DeviceControlsProps {
  device: DeviceSnapshot;
  disabled: boolean;
  onCommand: (action: string, payload: unknown) => void;
}

function DeviceControls({ device, disabled, onCommand }: DeviceControlsProps) {
  const setpointKey = device.id === 'air_conditioner' ? 'cooling_setpoint_c' : 'setpoint_c';
  const currentSetpoint = detailNumber(device.detail, 'setpoint_c');
  const [setpoint, setSetpoint] = useState(currentSetpoint ?? 21);
  const manualHold = device.detail.manual_hold === true;

  useEffect(() => {
    if (currentSetpoint !== null) {
      setSetpoint(currentSetpoint);
    }
  }, [currentSetpoint, device.id]);

  return (
    <div className="space-y-3">
      <p className="text-sm text-slate-300">{device.name}</p>

      {(device.category === 'shiftable' || device.category === 'charger') && (
        <div className="space-y-2">
          <div className="flex gap-2">
            <button
              type="button"
              className="btn-primary flex-1"
              disabled={disabled}
              onClick={() => onCommand('start', {})}
            >
              {manualHold ? 'Wznow' : 'Uruchom teraz'}
            </button>
            <button
              type="button"
              className="btn-secondary flex-1"
              disabled={disabled || manualHold}
              onClick={() => onCommand('cancel', {})}
            >
              Zatrzymaj
            </button>
          </div>
          {manualHold && (
            <p className="text-xs text-amber-300">
              Zatrzymane recznie - automatyka nie uruchomi urzadzenia, dopoki go nie wznowisz.
            </p>
          )}
        </div>
      )}

      {device.category === 'thermal' && currentSetpoint !== null && (
        <div>
          <div className="mb-1 flex items-center justify-between text-xs text-slate-400">
            <span>Nastawa</span>
            <span className="font-mono text-slate-200">{formatTemp(setpoint)}</span>
          </div>
          <input
            type="range"
            min={device.id === 'dhw_tank' ? 42 : 18}
            max={device.id === 'dhw_tank' ? 60 : 26}
            step={0.5}
            value={setpoint}
            disabled={disabled}
            onChange={(event) => setSetpoint(Number(event.target.value))}
            onMouseUp={() => onCommand('set_setpoint', { [setpointKey]: setpoint })}
            onTouchEnd={() => onCommand('set_setpoint', { [setpointKey]: setpoint })}
            className="w-full accent-sky-400"
            aria-label={`Nastawa urzadzenia ${device.name}`}
          />
        </div>
      )}

      {device.id === 'blinds' && (
        <div className="flex gap-2">
          {BLIND_POSITIONS.map((option) => (
            <button
              key={option.value}
              type="button"
              className="btn-secondary flex-1"
              disabled={disabled}
              onClick={() => onCommand('set_position', { position: option.value })}
            >
              {option.label}
            </button>
          ))}
        </div>
      )}

      {device.category === 'storage' && (
        <div className="flex flex-wrap gap-2">
          {BATTERY_MODES.map((mode) => (
            <button
              key={mode.value}
              type="button"
              className={`btn-secondary ${
                detailText(device.detail, 'mode') === mode.value ? 'border-sky-500/60' : ''
              }`}
              disabled={disabled}
              onClick={() => onCommand('set_battery_mode', { mode: mode.value })}
            >
              {mode.label}
            </button>
          ))}
        </div>
      )}

      {device.progress !== null && (
        <p className="text-xs text-slate-500">
          Postep zadania: {formatNumber(device.progress * 100, 0)}%
        </p>
      )}
    </div>
  );
}
