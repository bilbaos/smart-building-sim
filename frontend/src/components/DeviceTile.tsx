/**
 * Kafelek jednego urzadzenia na rzucie mieszkania.
 *
 * Kafelek pokazuje to, czego uzytkownik szuka w pierwszej kolejnosci: czy urzadzenie
 * pracuje, ile pobiera i - w przypadku zadan przesuwalnych - kiedy ma sie uruchomic
 * wzgledem terminu. Reszta stanu jest dostepna po rozwinieciu szczegolow.
 */

import type { DeviceSnapshot } from '@/api/types';
import { detailChips } from '@/lib/detail';
import { formatClock, formatKw, formatKwh } from '@/lib/format';
import { deviceIcon, stateStyle } from '@/lib/zones';

import { Badge, ProgressBar } from './ui';

interface DeviceTileProps {
  device: DeviceSnapshot;
  selected?: boolean;
  onSelect?: (deviceId: string) => void;
}

export function DeviceTile({ device, selected = false, onSelect }: DeviceTileProps) {
  const style = stateStyle(device.state);
  const chips = detailChips(device);
  const active = Math.abs(device.power_kw) > 0.01;

  return (
    <button
      type="button"
      onClick={onSelect ? () => onSelect(device.id) : undefined}
      disabled={!onSelect}
      aria-pressed={onSelect ? selected : undefined}
      className={`w-full rounded-xl border p-3 text-left transition-colors ${
        selected
          ? 'border-sky-500/60 bg-sky-500/10'
          : 'border-slate-800 bg-slate-900/60 hover:border-slate-700'
      } ${onSelect ? '' : 'cursor-default'}`}
    >
      <div className="flex items-start gap-2">
        <span className="text-xl leading-none" aria-hidden>
          {deviceIcon(device.icon)}
        </span>
        <div className="min-w-0 flex-1">
          <p className="truncate text-sm font-medium text-slate-100">{device.name}</p>
          <div className="mt-1 flex items-center gap-1.5">
            <span className={`h-1.5 w-1.5 rounded-full ${style.dot}`} aria-hidden />
            <span className="text-xs text-slate-400">{style.label}</span>
          </div>
        </div>
        <div className="text-right">
          <p
            className={`font-mono text-sm tabular-nums ${
              active ? 'text-slate-100' : 'text-slate-500'
            }`}
          >
            {formatKw(device.power_kw)}
          </p>
          <p className="text-[11px] text-slate-500">{formatKwh(device.energy_kwh, 2)}</p>
        </div>
      </div>

      {device.progress !== null && (
        <div className="mt-3">
          <ProgressBar value={device.progress} />
        </div>
      )}

      {(device.scheduled_start || device.deadline) && (
        <div className="mt-2 flex flex-wrap gap-1">
          {device.scheduled_start && (
            <Badge className="bg-sky-500/10 text-sky-300">
              start {formatClock(device.scheduled_start)}
            </Badge>
          )}
          {device.deadline && (
            <Badge className="bg-amber-500/10 text-amber-300">
              termin {formatClock(device.deadline)}
            </Badge>
          )}
        </div>
      )}

      {chips.length > 0 && (
        <dl className="mt-3 grid grid-cols-2 gap-x-3 gap-y-1 text-[11px]">
          {chips.map((chip) => (
            <div key={chip.key} className="flex justify-between gap-1">
              <dt className="truncate text-slate-500">{chip.label}</dt>
              <dd className="font-mono text-slate-300">{chip.value}</dd>
            </div>
          ))}
        </dl>
      )}
    </button>
  );
}
